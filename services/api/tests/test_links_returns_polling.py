"""Return addresses (IMP-23), fresh links (IMP-24) and polling instead of webhooks (IMP-25)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from conftest import applicant_ready, create_body, create_session, drain, fake_resolver, idem, run_capture
from fastapi.testclient import TestClient

from vv.api.app import create_app

HOME = "https://app.customer-a.example/welcome"


def _view(client, t, sid):
    return client.get(f"/v1/verifications/{sid}", headers=t.headers).json()


def _link(client, t, sid, key=None):
    return client.post(f"/v1/verifications/{sid}/links", headers={**t.headers, **(key or idem())})


def _register(client, t, url=HOME, name="Customer A"):
    return client.post("/v1/return-addresses", json={"url": url, "name": name}, headers=t.headers)


def _expire(owner, worker, sid):
    owner.execute("UPDATE sessions SET expires_at = now() - interval '1 second', hosted_token_expires_at = now() - "
                  "interval '1 second' WHERE id = %s", (sid,))
    drain(worker, 1)


def _ledger(owner, sid):
    return [(r["charge_type"], r["amount_minor"]) for r in owner.execute(
        "SELECT charge_type, amount_minor FROM usage_events WHERE session_id = %s AND charge_type <> 'message' "
        "ORDER BY created_at, id", (sid,)).fetchall()]


def _supplier_checks(owner, sid):
    return owner.execute("SELECT count(*) AS n FROM attempts WHERE session_id = %s", (sid,)).fetchone()["n"]


# ------------------------------------------------------------------ return address
def test_applicant_gets_the_registered_address_without_any_result(client, worker, make_tenant, settings):
    t = make_tenant()
    assert _register(client, t).status_code == 201
    created = create_session(client, t, return_url=HOME)
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "all_pass")
    drain(worker)
    view = client.get("/applicant/session").json()
    assert view["status"] == "completed"
    assert view["return_to"] == {"name": "Customer A", "url": HOME}  # exactly as registered: nothing appended


def test_only_an_exact_registered_address_of_this_customer(client, make_tenant, owner):
    a, b = make_tenant(), make_tenant()
    _register(client, a)
    for t, url in [(b, HOME), (a, HOME + "/"), (a, HOME + "?next=https://evil.example"), (a, HOME.upper()),
                   (a, "https://app.customer-a.example"), (a, "https://evil.example/welcome"),
                   (a, "https://app.customer-a.example@evil.example/welcome"), (a, "javascript:alert(1)"), (a, "")]:
        r = client.post("/v1/verifications", json=create_body(return_url=url), headers={**t.headers, **idem()})
        assert (r.status_code, r.json()["code"]) == (422, "return_url_not_registered"), url
    assert owner.execute("SELECT count(*) AS n FROM sessions WHERE tenant_id = ANY(%s) AND return_address_id IS NOT "
                         "NULL", ([a.id, b.id],)).fetchone()["n"] == 0


@pytest.mark.parametrize("url", [
    "http://app.example/x", "https://u:p@app.example/x", "https://app.example@evil.example/", "https://app.example/x?a=1",
    "https://app.example/x?", "https://app.example/x#done", "https://app.example/#", "javascript:alert(1)",
    "//app.example/x",
    "https:app.example", "https:///x", "https://", "HTTPS://app.example/x", "https://App.example/x",
    "https://app.example\\@evil.example/x", "https://app.example/x\ny", " https://app.example/x",
    "https://app.example/a b",
    "https://app.example:99999/x", "https://[::1]/x", "data:text/html,x", "https://app.example/" + "a" * 500])
def test_unsafe_addresses_cannot_be_registered(client, make_tenant, url):
    r = _register(client, make_tenant(), url)
    assert r.status_code in (400, 422), url


def test_register_list_and_remove(client, make_tenant):
    t, other = make_tenant(), make_tenant()
    made = _register(client, t).json()
    assert _register(client, t).json()["code"] == "return_url_exists"
    assert _register(client, t, HOME + "/2", "Bad\nname").status_code == 422
    assert client.get("/v1/return-addresses", headers=t.headers).json() == {"items": [made]}
    assert client.get("/v1/return-addresses", headers=other.headers).json() == {"items": []}
    path = f"/v1/return-addresses/{made['id']}"
    assert client.delete(path, headers=other.headers).status_code == 404
    created = create_session(client, t, return_url=HOME)
    assert client.delete(path, headers=t.headers).json() == {"id": made["id"], "state": "disabled"}
    # A removed address is no longer offered, also for a verification that was already under way.
    client.post("/applicant/exchange", json={"token": created["hosted_url"].rsplit("/", 1)[1]})
    assert client.get("/applicant/session").json()["return_to"] is None
    r = client.post("/v1/verifications", json=create_body(return_url=HOME), headers={**t.headers, **idem()})
    assert r.json()["code"] == "return_url_not_registered"
    assert _register(client, t).status_code == 201  # can be registered again


def test_a_key_that_creates_verifications_cannot_add_addresses(client, make_tenant):
    t = make_tenant(scopes=["sessions:create", "sessions:read"])
    assert _register(client, t).status_code == 403
    assert client.get("/v1/return-addresses", headers=t.headers).status_code == 403


def test_plain_http_only_for_local_development():
    from vv.errors import ApiError
    from vv.return_addresses import validate
    assert validate("http://localhost:5173/back", allow_local=True)
    with pytest.raises(ApiError):
        validate("http://localhost:5173/back", allow_local=False)


# ------------------------------------------------------------------ fresh link
def test_fresh_link_for_a_retry_keeps_one_charge(client, worker, make_tenant, settings, owner):
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "low_quality")
    drain(worker)
    assert _view(client, t, sid)["state"] == "action_required"
    key = idem()
    r = _link(client, t, sid, key)
    assert r.status_code == 201 and r.json()["session"]["id"] == sid
    assert r.json()["hosted_url"] != created["hosted_url"]
    assert _link(client, t, sid, key).json() == r.json()  # same key, same link
    with TestClient(client.app) as phone:
        token = r.json()["hosted_url"].rsplit("/", 1)[1]
        assert phone.post("/applicant/exchange", json={"token": token}).json()["status"] == "action_required"
        assert phone.post("/applicant/exchange", json={"token": token}).status_code == 404  # one use
        run_capture(phone, "all_pass")
    drain(worker)
    assert _view(client, t, sid)["state"] == "approved"
    assert _ledger(owner, sid) == [("reservation", 250), ("completed_verification", 250)]


def test_a_new_link_replaces_the_old_one(client, make_tenant):
    t = make_tenant()
    created = create_session(client, t)
    new = _link(client, t, created["session"]["id"]).json()
    for url, status in ((created["hosted_url"], 404), (new["hosted_url"], 200)):
        assert client.post("/applicant/exchange", json={"token": url.rsplit("/", 1)[1]}).status_code == status


def test_link_that_ran_out_continues_the_same_supplier_check(client, worker, make_tenant, settings, owner):
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    assert client.post("/applicant/attempts").status_code == 201  # capture opened, never finished
    _expire(owner, worker, sid)
    before = _view(client, t, sid)
    assert before["state"] == "expired"
    r = _link(client, t, sid)
    assert r.status_code == 201, r.text
    assert r.json()["session"]["state"] == "in_progress" and r.json()["session"]["revision"] == before["revision"] + 1
    client.post("/applicant/exchange", json={"token": r.json()["hosted_url"].rsplit("/", 1)[1]})
    run_capture(client, "all_pass")
    drain(worker)
    assert _view(client, t, sid)["state"] == "approved"
    assert _supplier_checks(owner, sid) == 1
    assert _ledger(owner, sid) == [("reservation", 250), ("reservation_release", -250), ("reservation", 250),
                                   ("completed_verification", 250)]
    events = [e["event_type"] for e in owner.execute("SELECT event_type FROM outbox WHERE resource_id = %s ORDER BY "
                                                     "resource_version", (sid,)).fetchall()]
    assert "verification.reopened" in events and events[-1] == "verification.completed"


def test_unused_link_can_run_out_twice(client, worker, make_tenant, owner):
    t = make_tenant(monthly_cap=1)
    sid = create_session(client, t)["session"]["id"]
    for _ in range(2):
        _expire(owner, worker, sid)
        assert _view(client, t, sid)["state"] == "expired"
        assert _link(client, t, sid).json()["session"]["state"] == "created"
    _expire(owner, worker, sid)
    assert sum(a for _, a in _ledger(owner, sid)) == 0  # every reservation was released again
    create_session(client, t, ref="another")  # and the monthly cap has room again
    assert _link(client, t, sid).json()["code"] == "quota.monthly_cap_reached"


@pytest.mark.parametrize("late", [False, True])
def test_no_link_once_a_check_was_submitted_without_an_outcome(client, worker, make_tenant, settings, owner, late):
    """Going on would mean a second supplier check, so a new verification is needed."""
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    if late:  # the photos arrive after the deadline; the browser never said "submitted"
        att = client.post("/applicant/attempts").json()
        _expire(owner, worker, sid)
        client.post("/dummy-provider/capture", json={"capture_token": att["capture_token"], "scenario": "all_pass"})
        drain(worker)
    else:
        run_capture(client, "provider_outage")
        _expire(owner, worker, sid)
    assert _view(client, t, sid)["state"] == "expired"
    r = _link(client, t, sid)
    assert (r.status_code, r.json()["code"]) == (409, "check_already_submitted")


def test_no_link_when_nothing_is_expected_from_the_applicant(client, worker, make_tenant, settings, owner):
    t, other = make_tenant(), make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    assert _link(client, other, sid).status_code == 404
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "all_pass")
    assert _link(client, t, sid).json()["code"] == "link_not_available"  # processing
    drain(worker)
    assert _link(client, t, sid).json()["code"] == "link_not_available"  # approved
    gone = create_session(client, t, ref="gone")["session"]["id"]
    client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
        "subject_id": "gone", "reason": "Erasure", "controller_authorisation_reference": "C-1"})
    assert _link(client, t, gone).status_code == 409


def test_links_are_bounded_in_number_and_time(client, make_tenant, owner):
    t = make_tenant()
    sid = create_session(client, t)["session"]["id"]
    owner.execute("UPDATE sessions SET created_at = now() - interval '13 days' WHERE id = %s", (sid,))
    assert _link(client, t, sid).status_code == 201
    left = owner.execute("SELECT hosted_token_expires_at <= created_at + interval '14 days' AS ok FROM sessions "
                         "WHERE id = %s", (sid,)).fetchone()
    assert left["ok"]
    owner.execute("UPDATE sessions SET created_at = now() - interval '15 days' WHERE id = %s", (sid,))
    assert _link(client, t, sid).json()["code"] == "link_limit_reached"
    many = create_session(client, t, ref="many")["session"]["id"]
    codes = [_link(client, t, many).status_code for _ in range(10)]
    assert codes == [201] * 9 + [409]


def test_retry_limit_gives_no_dead_link(client, worker, make_tenant, settings, owner):
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "low_quality")
    drain(worker)
    owner.execute("UPDATE sessions SET quality_retries_used = 2 WHERE id = %s", (sid,))
    assert _link(client, t, sid).json()["code"] == "retry_limit_reached"
    assert client.get("/applicant/session").json()["status"] == "retry_limit"


# ------------------------------------------------------------------ outage: the same check is collected later
def test_check_is_collected_when_the_supplier_is_back(client, worker, make_tenant, settings, owner):
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "provider_outage")

    def due():
        owner.execute("UPDATE provider_events SET next_attempt_at = now() WHERE session_id = %s", (sid,))
        drain(worker, 1)

    for _ in range(8):
        due()
    assert _view(client, t, sid)["state"] == "error"
    assert client.get("/applicant/session").json()["status"] == "delayed"
    owner.execute("UPDATE dummy_provider_attempts SET scenario = 'all_pass' WHERE provider_reference = (SELECT "
                  "provider_reference FROM attempts WHERE session_id = %s)", (sid,))
    due()
    assert _view(client, t, sid)["state"] == "approved"
    assert _supplier_checks(owner, sid) == 1


def test_outage_rechecks_stop_at_expiry(client, worker, make_tenant, settings, owner):
    t = make_tenant()
    created = create_session(client, t)
    sid = created["session"]["id"]
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "provider_outage")
    for _ in range(6):
        owner.execute("UPDATE provider_events SET next_attempt_at = now() WHERE session_id = %s", (sid,))
        drain(worker, 1)
    _expire(owner, worker, sid)
    owner.execute("UPDATE provider_events SET next_attempt_at = now() WHERE session_id = %s", (sid,))
    drain(worker, 1)
    st = owner.execute("SELECT processing_state FROM provider_events WHERE session_id = %s", (sid,)).fetchone()
    assert st["processing_state"] == "failed"


# ------------------------------------------------------------------ polling
def test_read_scope_is_enough_to_follow_a_verification(client, worker, make_tenant, settings, owner):
    from vv import auth
    t = make_tenant()
    with client.app.state.vv.db.tenant_tx(t.id) as conn:
        _, raw = auth.create_api_key(conn, settings.hmac_pepper, "test", t.id, ["sessions:read"], "poll", "pytest")
    reader = {"Authorization": f"Bearer {raw}"}
    created = create_session(client, t)
    path = f"/v1/verifications/{created['session']['id']}"
    assert client.get(path, headers=reader).json()["state"] == "created"
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "all_pass")
    drain(worker)
    r = client.get(path, headers=reader)
    assert r.json()["state"] == "approved" and r.json()["decision"]["outcome"] == "approved"
    assert owner.execute("SELECT count(*) AS n FROM webhook_deliveries WHERE tenant_id = %s", (t.id,)).fetchone()[
        "n"] == 0
    for method, p in (("POST", "/v1/verifications"), ("POST", path + "/links"), ("POST", "/v1/return-addresses")):
        r = client.request(method, p, headers={**reader, **idem()}, json=create_body() if p.endswith("ns") else
                           {"url": HOME, "name": "x"})
        assert r.status_code == 403, p


def test_rate_limit_is_visible_and_per_key(settings, make_tenant):
    app = create_app(replace(settings, api_rate_limit_per_minute=3), resolver=fake_resolver)
    a, b = make_tenant(), make_tenant()
    with TestClient(app) as c:
        def go(t):
            return c.get("/v1/verifications", headers=t.headers)
        for _ in range(3):  # start early enough in a minute that the window does not roll over
            first = go(a)
            if int(first.headers["RateLimit-Reset"]) > 5:
                break
            import time
            time.sleep(6)
        assert first.headers["RateLimit-Limit"] == "3"
        while (r := go(a)).status_code == 200:
            assert int(r.headers["RateLimit-Remaining"]) < 3
        assert r.status_code == 429 and r.json()["code"] == "rate_limited"
        assert 1 <= int(r.headers["Retry-After"]) <= 60 and r.headers["RateLimit-Remaining"] == "0"
        assert go(b).status_code == 200  # another customer is not affected
