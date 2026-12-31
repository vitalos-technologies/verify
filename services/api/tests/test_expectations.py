"""Expected date of birth and minimum age (IMP-21, IMP-22). Synthetic dates only; nobody's birthday."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import OWNER_DSN, applicant_ready, create_body, drain, idem, run_capture

from vv.admin import ADULT_POLICY, DEV_POLICY
from vv.domain.expectations import age_on, compare
from vv.domain.policy import CheckView, PolicyInvalid, evaluate, validate_definition
from vv.providers.dummy import SYNTHETIC_DATE_OF_BIRTH

ON_DOCUMENT = SYNTHETIC_DATE_OF_BIRTH.isoformat()
CANARY = "1971-03-29"
TODAY = date(2026, 12, 31)
OK = ("pass", ())


def _start(client, t, **over):
    r = client.post("/v1/verifications", json=create_body(**over), headers={**t.headers, **idem()})
    assert r.status_code == 201, r.text
    return r.json()


def _adult(client, t, dob=ON_DOCUMENT, **over):
    return _start(client, t, policy_id="adult_identity", expected_date_of_birth=dob, **over)


def _open(client, hosted_url):
    """The adult policy asks for no email, so notice and capture are enough."""
    assert client.post("/applicant/exchange", json={"token": hosted_url.rsplit("/", 1)[1]}).status_code == 200
    assert client.post("/applicant/notice", json={"notice_version": "notice-synthetic-1"}).status_code == 200


def _view(client, t, sid):
    return client.get(f"/v1/verifications/{sid}", headers=t.headers).json()


def _run(client, worker, t, created, scenario):
    _open(client, created["hosted_url"])
    run_capture(client, scenario)
    drain(worker)
    view = _view(client, t, created["session"]["id"])
    return view, {c["type"]: (c["result"], c["reasons"]) for c in view["checks"]}


# ------------------------------------------------------------------ pure rules
@pytest.mark.parametrize("born,today,age", [
    (date(2008, 12, 31), date(2026, 12, 31), 18), (date(2009, 1, 1), date(2026, 12, 31), 17),
    (date(2008, 2, 29), date(2026, 2, 28), 17), (date(2008, 2, 29), date(2026, 3, 1), 18),
])
def test_age_turns_on_the_birthday(born, today, age):
    assert age_on(born, today) == age


@pytest.mark.parametrize("document,shown,expected,dob,age", [
    (OK, date(1990, 1, 1), date(1990, 1, 1), "pass", "pass"),
    (OK, date(1990, 1, 2), date(1990, 1, 1), "fail", "pass"),
    (OK, date(2010, 1, 1), date(1990, 1, 1), "fail", "fail"),
    (OK, None, date(1990, 1, 1), "inconclusive", "inconclusive"),          # not read
    (OK, date(2030, 1, 1), date(1990, 1, 1), "inconclusive", "inconclusive"),  # impossible date is not a "no"
    (OK, date(1990, 1, 1), None, "inconclusive", "pass"),                  # expected date already erased
    (("fail", ("document.expired",)), date(1990, 1, 1), date(1990, 1, 1), "pass", "pass"),
    (("fail", ("document.authenticity_failed",)), date(1990, 1, 1), date(1990, 1, 1), "inconclusive", "inconclusive"),
    (("inconclusive", ("capture.low_quality",)), date(1990, 1, 1), date(1990, 1, 1), "inconclusive", "inconclusive"),
    (("error", ()), date(1990, 1, 1), date(1990, 1, 1), "not_run", "not_run"),
    (None, date(1990, 1, 1), date(1990, 1, 1), "not_run", "not_run"),
])
def test_yes_no_or_not_known(document, shown, expected, dob, age):
    out = compare(["date_of_birth_match", "minimum_age"], government_id=document, on_document=shown,
                  expected=expected, minimum_age=18, today=TODAY)
    assert [c.result for c in out] == [dob, age]
    assert all(c.reasons for c in out)


def test_a_contradicted_date_is_never_refused_automatically():
    """Whatever else is wrong and however many retries were used, a person decides."""
    results = [("pass", ()), ("fail", ("document.expired",)), ("inconclusive", ("capture.low_quality",)),
               ("fail", ("document.unsupported",))]
    for used in (0, 1, 2, 3):
        for result, reasons in results:
            for wrong in ("date_of_birth_match", "minimum_age"):
                views = [CheckView("a", "government_id", result, reasons), CheckView("b", "face_match", "pass"),
                         CheckView("c", "liveness", "pass"), CheckView("d", "date_of_birth_match", "pass"),
                         CheckView("e", "minimum_age", "pass"), CheckView("f", wrong, "fail", ("x",))]
                assert evaluate(ADULT_POLICY, views, quality_retries_used=used).outcome == "review_required"


def test_policy_minimum_age_is_stated_and_adult_only():
    validate_definition(ADULT_POLICY)
    no_age = {k: v for k, v in ADULT_POLICY.items() if k != "minimum_age"}
    for bad in (no_age, dict(ADULT_POLICY, minimum_age=17), dict(DEV_POLICY, minimum_age=18)):
        with pytest.raises(PolicyInvalid):
            validate_definition(bad)


# ------------------------------------------------------------------ outcomes through the API
@pytest.mark.parametrize("document_type", ["passport", "driving_licence", "identity_card"])
def test_adult_policy_approves_each_document(client, worker, make_tenant, document_type):
    t = make_tenant(policy=ADULT_POLICY)
    view, checks = _run(client, worker, t, _adult(client, t, document_type=document_type), "all_pass")
    assert view["state"] == "approved"
    assert checks == {"government_id": ("pass", []), "face_match": ("pass", []), "liveness": ("pass", []),
                      "date_of_birth_match": ("pass", ["date_of_birth.matches"]),
                      "minimum_age": ("pass", ["age.minimum_reached"])}


@pytest.mark.parametrize("scenario,dob,age", [
    ("wrong_date_of_birth", ("fail", ["date_of_birth.mismatch"]), ("pass", ["age.minimum_reached"])),
    ("under_18", ("fail", ["date_of_birth.mismatch"]), ("fail", ["age.below_minimum"])),
    ("date_of_birth_unreadable", ("inconclusive", ["date_of_birth.not_known"]), ("inconclusive", ["age.not_known"])),
])
def test_doubt_goes_to_a_person(client, worker, make_tenant, owner, scenario, dob, age):
    t = make_tenant(policy=ADULT_POLICY)
    view, checks = _run(client, worker, t, _adult(client, t), scenario)
    assert view["state"] == "review_required" and view["decision"]["outcome"] == "review_required"
    assert checks["date_of_birth_match"] == dob and checks["minimum_age"] == age
    assert owner.execute("SELECT count(*) AS n FROM reviews WHERE session_id = %s AND status = 'open'",
                         (view["id"],)).fetchone()["n"] == 1


def test_adult_policy_declines_only_an_expired_document_after_retries(client, worker, make_tenant):
    t = make_tenant(policy=ADULT_POLICY)
    created = _adult(client, t)
    view, _ = _run(client, worker, t, created, "document_expired")
    assert view["state"] == "action_required"
    for state in ("action_required", "declined"):
        run_capture(client, "document_expired")
        drain(worker)
        assert _view(client, t, created["session"]["id"])["state"] == state


def test_optional_on_any_policy_and_absent_means_unchanged(client, worker, make_tenant, settings):
    t = make_tenant()
    plain = _start(client, t, ref="plain")
    assert {c["type"] for c in plain["session"]["checks"]} == {"government_id", "face_match", "liveness", "email"}
    only_age = _start(client, t, ref="age", minimum_age=40)
    assert {c["type"] for c in only_age["session"]["checks"]} - {"minimum_age"} == {
        "government_id", "face_match", "liveness", "email"}
    applicant_ready(client, only_age["hosted_url"], settings)
    run_capture(client, "all_pass")  # born 1990: 36 or older, below 40 until 2030
    drain(worker)
    view = _view(client, t, only_age["session"]["id"])
    age = age_on(SYNTHETIC_DATE_OF_BIRTH, datetime.now(UTC).date())
    assert view["state"] == ("approved" if age >= 40 else "review_required")


def test_request_can_raise_but_not_lower_the_policy_age(client, make_tenant, owner):
    t = make_tenant(policy=dict(ADULT_POLICY, minimum_age=21))
    for asked, kept in ((18, 21), (25, 25)):
        sid = _adult(client, t, minimum_age=asked, ref=f"r{asked}")["session"]["id"]
        assert owner.execute("SELECT minimum_age FROM sessions WHERE id = %s", (sid,)).fetchone()["minimum_age"] == kept


def test_refused_requests_store_nothing_and_never_repeat_the_date(client, make_tenant, owner):
    t = make_tenant(policy=ADULT_POLICY)
    minor = (datetime.now(UTC).date() - timedelta(days=365 * 17)).isoformat()
    future = (datetime.now(UTC).date() + timedelta(days=30)).isoformat()
    cases = [({"expected_date_of_birth": minor}, 422, "adults_only"),
             ({"expected_date_of_birth": future}, 422, "expected_date_of_birth_invalid"),
             ({"expected_date_of_birth": "1850-01-01"}, 422, "expected_date_of_birth_invalid"),
             ({"expected_date_of_birth": "1990-02-30"}, 400, "invalid_request"),
             ({"expected_date_of_birth": "01/02/1990"}, 400, "invalid_request"),
             ({"expected_date_of_birth": ON_DOCUMENT, "minimum_age": 17}, 400, "invalid_request"),
             ({}, 422, "expected_date_of_birth_required")]
    for extra, status, code in cases:
        r = client.post("/v1/verifications", json=create_body(policy_id="adult_identity", **extra),
                        headers={**t.headers, **idem()})
        assert (r.status_code, r.json()["code"]) == (status, code), extra
        assert extra.get("expected_date_of_birth", "-none-") not in r.text
    for table in ("sessions", "expected_dates", "subjects", "idempotency_keys", "usage_events"):
        n = owner.execute(f"SELECT count(*) AS n FROM {table} WHERE tenant_id = %s", (t.id,)).fetchone()["n"]  # noqa: S608
        assert n == 0, table


# ------------------------------------------------------------------ the date stays sealed
def _dump(owner, tenant_id) -> str:
    tables = [r["table_name"] for r in owner.execute(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = "
        "'tenant_id' AND table_name IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public')").fetchall()]
    assert "expected_dates" in tables and "outbox" in tables
    return "\n".join(json.dumps(owner.execute(f"SELECT * FROM {x} WHERE tenant_id = %s", (tenant_id,)).fetchall(),  # noqa: S608
                                default=lambda v: v.hex() if isinstance(v, bytes) else str(v)) for x in tables)


def test_date_is_not_in_logs_webhooks_database_or_responses(client, worker, transport, make_tenant, owner, caplog):
    caplog.set_level(logging.INFO, logger="vv")
    t = make_tenant(policy=ADULT_POLICY)
    client.post("/v1/webhook-endpoints", headers=t.headers, json={
        "url": "https://hooks.customer-a.example/x",
        "events": ["verification.created", "verification.review_required"]})
    created = _adult(client, t, dob=CANARY)
    view, _ = _run(client, worker, t, created, "all_pass")  # the document shows another date
    assert view["state"] == "review_required"
    drain(worker)
    assert len(transport.calls) == 2
    seen = {"log": "\n".join(r.getMessage() for r in caplog.records), "webhook": repr(transport.calls),
            "response": json.dumps([created, view]), "database": _dump(owner, t.id)}
    for place, text in seen.items():
        for d in (CANARY, ON_DOCUMENT):
            for form in (d, d.replace("-", ""), d.encode().hex()):
                assert form not in text, (place, form)


def test_digest_of_the_request_cannot_be_guessed_back(client, make_tenant, owner):
    """A plain hash of the request would give the date away: there are only some 40,000 possible dates."""
    from vv import crypto
    t = make_tenant(policy=ADULT_POLICY)
    body = create_body(policy_id="adult_identity", expected_date_of_birth=CANARY)
    key = idem()
    first = client.post("/v1/verifications", json=body, headers={**t.headers, **key})
    assert client.post("/v1/verifications", json=body, headers={**t.headers, **key}).json() == first.json()
    other = client.post("/v1/verifications", json={**body, "expected_date_of_birth": "1971-03-30"},
                        headers={**t.headers, **key})
    assert other.status_code == 409 and other.json()["code"] == "idempotency_key_reused"
    row = owner.execute("SELECT request_digest FROM idempotency_keys WHERE tenant_id = %s", (t.id,)).fetchone()
    assert row["request_digest"] != crypto.canonical_digest(body)


def _erased(owner, sid) -> bool:
    r = owner.execute("SELECT e.sealed, e.erased_at, k.request_digest FROM expected_dates e LEFT JOIN "
                      "idempotency_keys k ON k.tenant_id = e.tenant_id AND k.key = e.idempotency_key "
                      "WHERE e.session_id = %s",
                      (sid,)).fetchone()
    assert (r["sealed"] is None) == (r["request_digest"] == "erased")
    return r["erased_at"] is not None


def test_date_follows_the_evidence_clock_and_holds(client, worker, make_tenant, owner):
    from vv.evidence import RETENTION_DAYS
    t = make_tenant(policy=ADULT_POLICY)
    held, free, fresh = (_adult(client, t, ref=r)["session"]["id"] for r in ("held", "free", "fresh"))
    days = owner.execute("SELECT extract(day FROM expires_at - created_at) AS d FROM expected_dates WHERE "
                         "session_id = %s", (free,)).fetchone()["d"]
    assert days == RETENTION_DAYS
    owner.execute("UPDATE expected_dates SET expires_at = now() - interval '1 second' WHERE session_id = ANY(%s)",
                  ([held, free],))
    owner.execute("UPDATE sessions SET appeal_hold_until = now() + interval '1 day' WHERE id = %s", (held,))
    drain(worker, 1)
    assert [_erased(owner, s) for s in (held, free, fresh)] == [False, True, False]


def test_subject_deletion_erases_the_date(client, worker, make_tenant, owner):
    t = make_tenant(policy=ADULT_POLICY)
    sid = _adult(client, t, ref="gone")["session"]["id"]
    r = client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
        "subject_id": "gone", "reason": "Erasure", "controller_authorisation_reference": "C-1"})
    assert r.status_code == 202
    drain(worker, 2)
    assert _erased(owner, sid)


def test_replay_after_restore_erases_the_date(client, make_tenant, owner):
    from vv.deletion import replay_tombstones
    t = make_tenant(policy=ADULT_POLICY)
    sid = _adult(client, t, ref="restored")["session"]["id"]
    client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
        "subject_id": "restored", "reason": "Erasure", "controller_authorisation_reference": "C-1"})
    replay_tombstones(OWNER_DSN)
    assert _erased(owner, sid)


def test_erased_before_the_check_means_not_known(client, worker, make_tenant, owner):
    t = make_tenant(policy=ADULT_POLICY)
    created = _adult(client, t)
    owner.execute("UPDATE expected_dates SET expires_at = now() - interval '1 second' WHERE session_id = %s",
                  (created["session"]["id"],))
    drain(worker, 1)
    view, checks = _run(client, worker, t, created, "all_pass")
    assert view["state"] == "review_required"
    assert checks["date_of_birth_match"] == ("inconclusive", ["date_of_birth.not_known"])
    assert checks["minimum_age"][0] == "pass"


def test_only_a_reviewer_holding_the_case_sees_the_date(client, worker, make_tenant, owner):
    from test_at24_evidence import _browser, _member
    t = make_tenant(policy=ADULT_POLICY)
    created = _adult(client, t)
    sid = created["session"]["id"]
    _run(client, worker, t, created, "wrong_date_of_birth")
    path = f"/console/verifications/{sid}/expected-date-of-birth/reveal"
    why = {"reason": "Comparing with the document"}
    reviewer, developer = (_browser(client.app, t.id, _member(t, role)[0]) for role in ("reviewer", "developer"))
    other = make_tenant()
    stranger = _browser(client.app, other.id, other.owner_subject)
    try:
        assert developer.post(path, json=why).status_code == 403
        assert stranger.post(path, json=why).status_code == 404
        assert reviewer.post(path, json=why).status_code == 403  # not claimed yet
        review = reviewer.get("/console/reviews").json()["items"][0]
        reviewer.post(f"/console/reviews/{review['id']}/claim")
        r = reviewer.post(path, json=why)
        assert r.status_code == 200 and r.json() == {"expected_date_of_birth": ON_DOCUMENT}
        audits = owner.execute("SELECT action, reason FROM audit_events WHERE object_id = %s AND action LIKE "
                               "'expected_date%%'", (sid,)).fetchall()
        assert audits == [{"action": "expected_date.reveal", "reason": why["reason"]}]
    finally:
        for b in (reviewer, developer, stranger):
            b.__exit__(None, None, None)
