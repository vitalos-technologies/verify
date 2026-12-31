"""Didit adapter skeleton against hand-written fixtures (tests/fixtures/didit/README.md). Nothing here is connected."""

from __future__ import annotations

import copy
import hmac
import json
import time
from hashlib import sha256
from pathlib import Path

import httpx
import pytest

from vv.domain.coverage import CoverageRegistry
from vv.providers.base import EventRejected, ProviderUnavailable
from vv.providers.didit import DiditAdapter

FIXTURES = Path(__file__).parent / "fixtures/didit"
SECRET = b"synthetic-secret"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


REF = load("create_session")["session_id"]


def adapter(answer) -> tuple[DiditAdapter, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        out = answer(request) if callable(answer) else answer
        return out if isinstance(out, httpx.Response) else httpx.Response(200, json=out)

    return DiditAdapter(api_key="synthetic", webhook_secret=SECRET, workflow_id="wf-synthetic",
                        client=httpx.Client(transport=httpx.MockTransport(handler))), seen


def fetch(**changes):
    d = copy.deepcopy(load("decision_approved"))
    for path, value in changes.items():
        key, _, field = path.partition("__")
        if field:
            d[key][0][field] = value
        else:
            d[key] = value
    obs = adapter(d)[0].fetch_result(REF, correlation_id="c")
    return obs, {c.type: (c.result, c.reasons) for c in obs.checks}


def test_it_is_not_connected(app, worker, settings):
    assert set(app.state.vv.providers) == {"dummy", "by_hand"} and set(worker.providers) == {"dummy"}
    registry = CoverageRegistry.load(settings.coverage_path)
    assert "didit" not in registry.providers and all(e.provider != "didit" for e in registry.entries)


def test_create_sends_only_our_attempt_id():
    a, seen = adapter(load("create_session"))
    h = a.create_attempt(session_id="ver_1", attempt_id="att_1", idempotency_key="att_1", correlation_id="req_1")
    assert (h.provider_reference, h.capture_url) == (REF, "https://verify.didit.me/session/synthetic")
    assert json.loads(seen[0].content) == {"workflow_id": "wf-synthetic", "vendor_data": "att_1"}
    assert seen[0].headers["x-api-key"] == "synthetic" and seen[0].url.host == "verification.didit.me"


def test_clean_approval_passes_and_reads_the_date():
    obs, checks = fetch()
    assert checks == {"government_id": ("pass", ()), "face_match": ("pass", ()), "liveness": ("pass", ())}
    assert obs.document_date_of_birth.isoformat() == "1990-01-01"
    assert "1990" not in repr(obs)


@pytest.mark.parametrize("changes,check,result,reason", [
    ({"id_verifications__status": "Declined"}, "government_id", "fail", "document.authenticity_failed"),
    ({"id_verifications__status": "In Review"}, "government_id", "inconclusive", "document.not_confirmed"),
    ({"id_verifications__warnings": [{"risk": "SOMETHING_NEW"}]}, "government_id", "inconclusive",
     "document.not_confirmed"),
    ({"id_verifications__expiration_date": "2020-01-01"}, "government_id", "fail", "document.expired"),
    ({"id_verifications__expiration_date": None}, "government_id", "inconclusive", "document.expiry_not_known"),
    ({"id_verifications": []}, "government_id", "not_run", "evidence.missing"),
    ({"face_matches__status": "Declined"}, "face_match", "fail", "face.no_match"),
    ({"face_matches": None}, "face_match", "not_run", "evidence.missing"),
    ({"liveness_checks__status": "Declined"}, "liveness", "fail", "liveness.failed"),
    ({"liveness_checks__status": "New Status"}, "liveness", "inconclusive", "liveness.inconclusive"),
    ({"status": "In Review"}, "government_id", "inconclusive", "document.not_confirmed"),
    ({"status": "Declined"}, "government_id", "inconclusive", "document.not_confirmed"),
])
def test_doubt_is_never_a_pass(changes, check, result, reason):
    checks = fetch(**changes)[1]
    assert checks[check][0] == result and reason in checks[check][1]


def test_expired_and_forged_is_not_reported_as_only_expired():
    checks = fetch(id_verifications__expiration_date="2020-01-01", id_verifications__status="Declined",
                   id_verifications__warnings=[{"risk": "DOCUMENT_EXPIRED"}, {"risk": "OTHER"}])[1]
    assert checks["government_id"] == ("fail", ("document.expired", "document.not_confirmed"))


@pytest.mark.parametrize("shown", ["", "01/01/1990", "1990-13-01", None, 19900101])
def test_unreadable_date_is_not_known(shown):
    assert fetch(id_verifications__date_of_birth=shown)[0].document_date_of_birth is None


@pytest.mark.parametrize("status", ["Not Started", "In Progress", "Awaiting User", "Resubmitted", "Abandoned",
                                    "Expired"])
def test_unfinished_is_pending(status):
    obs, checks = fetch(status=status)
    assert obs.status == "pending" and checks == {}


@pytest.mark.parametrize("answer", [
    httpx.Response(500), httpx.Response(429), httpx.Response(401), httpx.Response(200, text="<html>"),
    httpx.Response(200, json=[]), httpx.Response(302, headers={"location": "https://other.example/"}),
    {**load("decision_approved"), "status": "Something Else"}, {**load("decision_approved"), "session_id": "other"}])
def test_trouble_is_an_outage_not_a_failed_check(answer):
    with pytest.raises(ProviderUnavailable):
        adapter(answer)[0].fetch_result(REF, correlation_id="c")


def test_network_failure_is_an_outage():
    def broken(request):
        raise httpx.ConnectTimeout("x")
    with pytest.raises(ProviderUnavailable):
        adapter(broken)[0].fetch_result(REF, correlation_id="c")


def test_reference_cannot_change_the_path():
    a, seen = adapter({})
    for ref in ("../users", REF + "/delete", ""):
        with pytest.raises(ProviderUnavailable):
            a.fetch_result(ref, correlation_id="c")
    assert seen == []


def _signed(secret=SECRET, header="X-Signature", **over):
    body = json.dumps({**load("webhook_status_updated"), "timestamp": int(time.time()), **over}).encode()
    return body, {header: hmac.new(secret, body, sha256).hexdigest()}


def test_webhook_signature_and_age():
    a, _ = adapter({})
    for header in ("X-Signature", "x-signature-previous"):
        body, headers = _signed(header=header)
        assert a.authenticate_event(body, headers).provider_reference == REF
    body, headers = _signed()
    bad = [(body + b" ", headers), (body, {}), (body, {"X-Signature": ""}), _signed(secret=b"other"),
           _signed(timestamp=int(time.time()) - 301), _signed(timestamp="x"),
           (body, {"X-Signature-Simple": headers["X-Signature"]})]
    for b, h in bad:
        with pytest.raises(EventRejected):
            a.authenticate_event(b, h)


def test_deletion_covers_the_user_profile_and_is_confirmed_by_asking():
    state = {"gone": False}

    def server(request):
        if request.method == "GET":
            return httpx.Response(404) if state["gone"] else load("decision_approved")
        if request.method == "DELETE":
            state["gone"] = True
            return load("delete_session")
        return {}
    a, seen = adapter(server)
    assert not a.deletion_confirmed(REF, correlation_id="del_1")
    a.request_deletion(REF, correlation_id="del_1")
    calls = [(r.method, r.url.path, json.loads(r.content)) for r in seen if r.method != "GET"]
    assert calls == [("POST", "/v3/users/delete/", {"vendor_data_list": ["att_synthetic"]}),
                     ("DELETE", f"/v3/session/{REF}/delete/", {"deletion_instruction": "privacy_erasure",
                                                               "instruction_id": "del_1"})]
    assert a.deletion_confirmed(REF, correlation_id="del_1")
    assert a.request_deletion(REF, correlation_id="del_1")  # safe to repeat
