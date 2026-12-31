"""Adopted from the third independent review (31 Dec 2026): races, outages, billing, isolation, odd input."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import psycopg
import pytest
from conftest import applicant_ready, create_body, create_session, drain, idem, run_capture
from fastapi.testclient import TestClient
from test_links_returns_polling import _expire, _ledger, _link, _register, _view

from vv import applicant as ap
from vv import events
from vv.admin import ADULT_POLICY
from vv.providers.base import ProviderUnavailable


def tok(u):
    return u.rsplit("/", 1)[1]


def test_race_exchange_old_token_vs_new_link(client, make_tenant, settings, monkeypatch):
    """old token looked up, link committed, then exchange continues."""
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    db = client.app.state.vv.db
    orig = db.tenant_tx
    new = {}

    @contextmanager
    def hooked(tid):
        if not new:
            new["x"] = 1
            r = _link(client, t, sid)
            assert r.status_code == 201
            new["url"] = r.json()["hosted_url"]
        with orig(tid) as conn:
            yield conn

    class D:
        system_tx = staticmethod(db.system_tx)
        tenant_tx = staticmethod(hooked)

    old_ok = True
    try:
        ap.exchange_token(D, tok(c["hosted_url"]), 7200)
    except Exception as e:
        old_ok = False
    r = client.post("/applicant/exchange", json={"token": tok(new["url"])})
    print("OLD accepted:", old_ok, " NEW:", r.status_code)
    assert not old_ok and r.status_code == 200


def test_old_cookie_after_new_link(client, make_tenant, settings):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    h = client.post("/applicant/handoff").json()["handoff_token"]
    assert _link(client, t, sid).status_code == 201
    r = client.post("/applicant/attempts")
    r2 = client.post("/applicant/handoff/exchange", json={"token": h})
    print("old cookie attempt", r.status_code, "old handoff", r2.status_code)
    assert r.status_code != 201 and r2.status_code != 200


def _advance(owner):
    owner.execute("UPDATE provider_events SET next_attempt_at=now()-interval '1 second' WHERE processing_state='retry'")


def test_outage_until_expiry_then_link(client, make_tenant, settings, worker, owner, monkeypatch):
    """capture done, page closed before /submitted, supplier out until expiry"""
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    att = client.post("/applicant/attempts").json()
    assert (
        client.post(
            "/dummy-provider/capture", json={"capture_token": att["capture_token"], "scenario": "all_pass"}
        ).status_code
        == 200
    )
    prov = worker.providers["dummy"]
    orig = prov.fetch_result

    def out(*a, **k):
        raise ProviderUnavailable("x")

    prov.fetch_result = out
    for _ in range(6):
        drain(worker, 1)
        _advance(owner)
    print("state", _view(client, t, sid)["state"])
    _expire(owner, worker, sid)
    _advance(owner)
    drain(worker, 1)
    print(
        "events",
        owner.execute(
            "select processing_state,outcome_note,attempts from provider_events where session_id=%s", (sid,)
        ).fetchall(),
    )
    prov.fetch_result = orig
    r = _link(client, t, sid)
    print("link", r.status_code, r.json().get("code"))
    if r.status_code == 201:
        client.post("/applicant/exchange", json={"token": tok(r.json()["hosted_url"])})
        a = client.post("/applicant/attempts")
        print("attempt", a.status_code)
        x = client.post(
            "/dummy-provider/capture", json={"capture_token": a.json()["capture_token"], "scenario": "all_pass"}
        )
        print("capture", x.status_code, x.text)
        _advance(owner)
        drain(worker)
        print("final", _view(client, t, sid)["state"])
        assert _view(client, t, sid)["state"] == "approved"


def test_long_outage_then_pending(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "provider_outage")
    for _ in range(5):
        drain(worker, 1)
        _advance(owner)
    assert _view(client, t, sid)["state"] == "error"
    owner.execute("UPDATE provider_events SET attempts=25 WHERE session_id=%s", (sid,))  # ~5.5 h outage
    owner.execute(
        "UPDATE dummy_provider_attempts SET scenario='all_pass' WHERE provider_reference=(select provider_reference from attempts where session_id=%s)",
        (sid,),
    )
    st = worker.store
    orig = st.put
    n = {"c": 0}

    def put(*a, **k):
        n["c"] += 1
        if n["c"] == 1:
            raise OSError("transient")
        return orig(*a, **k)

    st.put = put
    _advance(owner)
    drain(worker, 1)
    st.put = orig
    _advance(owner)
    drain(worker, 2)
    print(
        owner.execute(
            "select processing_state,outcome_note from provider_events where session_id=%s", (sid,)
        ).fetchall(),
        _view(client, t, sid)["state"],
    )
    assert _view(client, t, sid)["state"] == "approved"


def test_pending_after_30h(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "provider_outage")
    for _ in range(5):
        drain(worker, 1)
        _advance(owner)
    owner.execute("UPDATE provider_events SET attempts=119 WHERE session_id=%s", (sid,))
    q = "UPDATE dummy_provider_attempts SET scenario='all_pass', status=%s WHERE provider_reference=(select provider_reference from attempts where session_id=%s)"
    owner.execute(q, ("awaiting_capture", sid))
    _advance(owner)
    drain(worker, 1)
    owner.execute(q, ("completed", sid))
    _advance(owner)
    drain(worker, 1)
    print(
        owner.execute(
            "select processing_state,outcome_note from provider_events where session_id=%s", (sid,)
        ).fetchall()
    )
    assert _view(client, t, sid)["state"] == "approved"


def test_provider_error_collected_later(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "provider_error")
    drain(worker)
    st = _view(client, t, sid)["state"]
    owner.execute(
        "UPDATE dummy_provider_attempts SET scenario='all_pass' WHERE provider_reference=(select provider_reference from attempts where session_id=%s)",
        (sid,),
    )
    owner.execute("UPDATE provider_events SET next_attempt_at=now()-interval '1 day'")
    drain(worker)
    ev = owner.execute("select processing_state from provider_events where session_id=%s", (sid,)).fetchall()
    l1 = _link(client, t, sid).json().get("code")
    st2 = _view(client, t, sid)["state"]
    _expire(owner, worker, sid)
    l2 = _link(client, t, sid).json().get("code")
    print(st, st2, ev, l1, l2)
    assert st2 == "approved"


def test_cap_429_retry_after(client, make_tenant):
    t = make_tenant(monthly_cap=1)
    create_session(client, t)
    r = client.post("/v1/verifications", json=create_body(ref="z"), headers={**t.headers, **idem()})
    print(r.status_code, r.json(), r.headers.get("Retry-After"))
    assert "Retry-After" in r.headers


def test_reviewer_action_required_after_deadline(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "face_no_match")
    drain(worker)
    v = _view(client, t, sid)
    assert v["state"] == "review_required"
    owner.execute(
        "UPDATE sessions SET expires_at=now()-interval '1 hour', created_at=now()-interval '73 hours' WHERE id=%s",
        (sid,),
    )
    r = client.post(
        f"/v1/verifications/{sid}/decisions",
        headers={**t.headers, **idem()},
        json={
            "expected_revision": v["revision"],
            "outcome": "action_required",
            "reason": "please take the photo again",
            "method": "evidence_review",
            "evidence_ids": [v["checks"][0]["id"]],
        },
    )
    assert r.status_code == 200, r.text
    drain(worker, 1)
    s = _view(client, t, sid)["state"]
    got = _link(client, t, sid)
    print(
        "after one worker cycle:",
        s,
        "link",
        got.status_code,
        got.json().get("session", {}).get("state"),
        _ledger(owner, sid),
    )
    assert s == "action_required"


def test_month_boundary_release(client, make_tenant, worker, owner):
    t = make_tenant(monthly_cap=2)
    a = [create_session(client, t, ref=f"r{i}")["session"]["id"] for i in range(2)]
    owner.execute("ALTER TABLE usage_events DISABLE TRIGGER USER")
    owner.execute(
        "UPDATE usage_events SET created_at=date_trunc('month',now())-interval '1 day' WHERE tenant_id=%s", (t.id,)
    )
    for s in a:
        _expire(owner, worker, s)
    owner.execute("ALTER TABLE usage_events ENABLE TRIGGER USER")
    n = 0
    for i in range(6):
        n += (
            client.post("/v1/verifications", json=create_body(ref=f"n{i}"), headers={**t.headers, **idem()}).status_code
            == 201
        )
    print("created this month with cap 2:", n)
    assert n == 2


@pytest.mark.parametrize(
    "url",
    ["https://a\u0000b", "https://x.example/\ud800".encode("utf-16", "surrogatepass").decode("utf-16", "replace")],
)
def test_nul_return_url(client, make_tenant, url):
    t = make_tenant()
    c = TestClient(client.app, raise_server_exceptions=False)
    r = c.post("/v1/verifications", json=create_body(return_url=url), headers={**t.headers, **idem()})
    print(r.status_code)
    assert r.status_code < 500


def test_link_replay_after_deletion(client, make_tenant, worker, owner):
    t = make_tenant()
    c = create_session(client, t, ref="anna.secret")
    sid = c["session"]["id"]
    k = idem()
    assert _link(client, t, sid, k).status_code == 201
    r = client.post(
        "/v1/deletions",
        headers={**t.headers, **idem()},
        json={"subject_id": "anna.secret", "reason": "asked for", "controller_authorisation_reference": "c1"},
    )
    assert r.status_code == 202
    drain(worker, 3)
    r = _link(client, t, sid, k)
    print(r.status_code, "anna.secret" in r.text, _view(client, t, sid)["external_reference"])
    assert "anna.secret" not in r.text


def test_parallel_links(client, make_tenant, worker, owner):
    for exp in (False, True):
        t = make_tenant()
        sid = create_session(client, t)["session"]["id"]
        if exp:
            _expire(owner, worker, sid)
        with ThreadPoolExecutor(8) as ex:
            rs = list(ex.map(lambda i: _link(client, t, sid), range(8)))
        assert all(r.status_code == 201 for r in rs), [r.text for r in rs]
        ok = [client.post("/applicant/exchange", json={"token": tok(r.json()["hosted_url"])}).status_code for r in rs]
        assert ok.count(200) == 1
        got = _ledger(owner, sid)
        assert sum(1 for x in got if x[0] == "reservation") == (2 if exp else 1), got


def test_parallel_same_key(client, make_tenant):
    t = make_tenant()
    sid = create_session(client, t)["session"]["id"]
    k = idem()
    with ThreadPoolExecutor(8) as ex:
        rs = list(ex.map(lambda i: _link(client, t, sid, k), range(8)))
    assert len({r.json()["hosted_url"] for r in rs}) == 1


def test_link_vs_expiry_parallel(client, make_tenant, worker, owner):
    from vv import events

    t = make_tenant()
    for i in range(25):
        sid = create_session(client, t, ref=f"p{i}")["session"]["id"]
        owner.execute("UPDATE sessions SET expires_at=now()-interval '1 second' WHERE id=%s", (sid,))
        with ThreadPoolExecutor(3) as ex:
            a = ex.submit(events.expire_sessions, worker.db)
            b = ex.submit(_link, client, t, sid)
            r = b.result()
            a.result()
        assert r.status_code == 201, r.text
        got = [x[1] for x in _ledger(owner, sid)]
        s = _view(client, t, sid)
        assert s["state"] == "created" and sum(got) == 250, (s["state"], got)


def test_cap_parallel_reopen_create(client, make_tenant, worker, owner):
    t = make_tenant(monthly_cap=3)
    ids = [create_session(client, t, ref=f"c{i}")["session"]["id"] for i in range(3)]
    for s in ids:
        _expire(owner, worker, s)
    f = [lambda s=s: _link(client, t, s) for s in ids] + [
        lambda i=i: client.post("/v1/verifications", json=create_body(ref=f"d{i}"), headers={**t.headers, **idem()})
        for i in range(5)
    ]
    with ThreadPoolExecutor(8) as ex:
        rs = [x.result().status_code for x in [ex.submit(g) for g in f]]
    assert rs.count(201) == 3, rs


def test_reopen_many_one_charge(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    sid = create_session(client, t)["session"]["id"]
    for _ in range(4):
        _expire(owner, worker, sid)
        r = _link(client, t, sid)
        assert r.status_code == 201
    applicant_ready(client, r.json()["hosted_url"], settings)
    run_capture(client, "all_pass")
    drain(worker)
    got = _ledger(owner, sid)
    assert _view(client, t, sid)["state"] == "approved"
    assert (
        sum(1 for x in got if x[0] == "completed_verification") == 1
        and sum(x[1] for x in got if x[0] != "completed_verification") == 250
    ), got


def test_link_vs_late_event(client, make_tenant, settings, worker, owner):
    for order in ("event_first", "link_first"):
        t = make_tenant()
        c = create_session(client, t)
        sid = c["session"]["id"]
        applicant_ready(client, c["hosted_url"], settings)
        a = client.post("/applicant/attempts").json()
        owner.execute("UPDATE sessions SET expires_at=now()-interval '1 second' WHERE id=%s", (sid,))
        events.expire_sessions(worker.db)
        client.post("/dummy-provider/capture", json={"capture_token": a["capture_token"], "scenario": "all_pass"})
        if order == "event_first":
            drain(worker)
            r = _link(client, t, sid)
            assert r.json()["code"] == "check_already_submitted"
        else:
            assert _link(client, t, sid).status_code == 201
            drain(worker)
            assert _view(client, t, sid)["state"] == "approved"
        assert owner.execute("select count(*) n from attempts where session_id=%s", (sid,)).fetchone()["n"] == 1


def test_cross_tenant_and_rls(client, make_tenant, owner, settings):
    a, b = make_tenant(), make_tenant()
    _register(client, a)
    s = create_session(client, a, expected_date_of_birth="1990-01-01")["session"]["id"]
    assert _link(client, b, s).status_code == 404
    for dsn in (settings.app_dsn, settings.worker_dsn):
        with psycopg.connect(dsn) as c:
            for ten in ("", b.id):
                c.execute("select set_config('app.tenant_id',%s,false)", (ten,))
                for tb in ("return_addresses", "expected_dates"):
                    # Without a customer, the worker may list expired dates only (worker_scan); a live one is never shown.
                    due = " where expires_at >= now()" if tb == "expected_dates" and not ten else ""
                    assert c.execute(f"select count(*) from {tb}{due}").fetchone()[0] == 0
                    assert c.execute(f"select count(*) from {tb} where tenant_id = %s", (a.id,)).fetchone()[0] == 0
                    assert c.execute(f"update {tb} set created_at=now()").rowcount == 0
                with pytest.raises(psycopg.Error):
                    c.execute(
                        "insert into return_addresses(tenant_id,id,url,name,created_by) values (%s,'x','u','n','c')",
                        (a.id,),
                    )
                c.rollback()


def test_dob_nowhere(client, make_tenant, settings, worker, owner, caplog, transport):
    t = make_tenant(policy=ADULT_POLICY)
    k = idem()
    client.post(
        "/v1/webhook-endpoints",
        headers=t.headers,
        json={
            "url": "https://hooks.customer-a.example/x",
            "events": ["verification.created", "verification.review_required"],
        },
    )
    B = create_body(policy_id="adult_identity", expected_date_of_birth="1973-11-29")
    r = client.post("/v1/verifications", json=B, headers={**t.headers, **k})
    assert r.status_code == 201
    sid = r.json()["session"]["id"]
    applicant_ready(client, r.json()["hosted_url"], settings)
    run_capture(client, "wrong_date_of_birth")
    drain(worker, 5)
    v = _view(client, t, sid)
    assert v["state"] == "review_required"
    dump = ""
    for x in owner.execute("select tablename t from pg_tables where schemaname='public'").fetchall():
        for r2 in owner.execute(f"select row_to_json(q)::text j from {x['t']} q").fetchall():
            dump += r2["j"]
    alltext = dump + caplog.text + json.dumps(v) + r.text + repr(transport.calls)
    for needle in ("1973-11-29", "19731129", "1985-05-05", b"b'1973".hex()):
        assert needle not in alltext
    assert transport.calls
    # 30-day
    owner.execute("update expected_dates set expires_at=now()+interval '2 second' where session_id=%s", (sid,))
    drain(worker, 1)
    def q():
        return owner.execute("select sealed is null e from expected_dates where session_id=%s", (sid,)).fetchone()["e"]

    assert not q()
    owner.execute("update expected_dates set expires_at=now()-interval '1 second' where session_id=%s", (sid,))
    drain(worker, 1)
    assert q()
    r = client.post("/v1/verifications", json=B, headers={**t.headers, **k})
    assert r.json()["code"] == "idempotency_key_reused"


def test_dup_event_old_attempt_outage(client, make_tenant, settings, worker, owner):
    """second event of attempt 1 in retry while applicant is on attempt 2"""
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "low_quality")
    drain(worker)
    assert _view(client, t, sid)["state"] == "action_required"
    ref = owner.execute("select provider_reference r from attempts where session_id=%s", (sid,)).fetchone()["r"]
    a2 = client.post("/applicant/attempts").json()
    p = client.app.state.vv.providers["dummy"]
    raw, h = p.build_callback(ref)
    assert client.post("/callbacks/dummy", content=raw, headers=h).status_code == 202
    w = worker.providers["dummy"]
    o = w.fetch_result

    def out(*a, **k):
        raise ProviderUnavailable("x")

    w.fetch_result = out
    for _ in range(6):
        drain(worker, 1)
        _advance(owner)
    w.fetch_result = o
    print("state", _view(client, t, sid)["state"])
    assert _view(client, t, sid)["state"] == "in_progress"


def test_deletion_open_link_parallel(client, make_tenant, worker, owner):
    t = make_tenant()
    for i in range(20):
        c = create_session(client, t, ref=f"q{i}")
        sid = c["session"]["id"]
        with ThreadPoolExecutor(2) as ex:
            got = ex.submit(_link, client, t, sid)
            d = ex.submit(
                lambda: client.post(
                    "/v1/deletions",
                    headers={**t.headers, **idem()},
                    json={"subject_id": f"q{i}", "reason": "asked", "controller_authorisation_reference": "c"},
                )
            )
            got = got.result()
            d = d.result()
        assert d.status_code == 202 and got.status_code in (201, 409), (got.text, d.text)
        if got.status_code == 201:
            assert client.post("/applicant/exchange", json={"token": tok(got.json()["hosted_url"])}).status_code == 404
        assert _link(client, t, sid).status_code == 409


def test_14_days(client, make_tenant, worker, owner):
    t = make_tenant()
    sid = create_session(client, t)["session"]["id"]
    owner.execute("update sessions set created_at=now()-interval '14 days'+interval '5 minutes' where id=%s", (sid,))
    r = _link(client, t, sid)
    assert r.status_code == 201
    x = owner.execute(
        "select hosted_token_expires_at-created_at d, expires_at-created_at e from sessions where id=%s", (sid,)
    ).fetchone()
    print(x)
    assert x["d"].days == 14 and x["d"].seconds == 0
    owner.execute("update sessions set created_at=now()-interval '14 days 1 second' where id=%s", (sid,))
    assert _link(client, t, sid).json()["code"] == "link_limit_reached"


@pytest.mark.parametrize(
    "b",
    [
        {"expected_date_of_birth": "2015-01-01"},
        {"expected_date_of_birth": "1990-02-30"},
        {"expected_date_of_birth": "١٩٩٠-٠١-٠١"},
        {"expected_date_of_birth": "1990-01-01\n"},
        {"expected_date_of_birth": 19900101},
        {"expected_date_of_birth": "0001-01-01"},
        {"minimum_age": 17},
        {"minimum_age": True},
        {"minimum_age": 18.5},
        {"minimum_age": 10**30},
    ],
)
def test_odd(client, make_tenant, b):
    t = make_tenant()
    r = client.post("/v1/verifications", json=create_body(**b), headers={**t.headers, **idem()})
    print(b, r.status_code, r.json()["message"])
    assert r.status_code in (400, 422) and str(list(b.values())[0]) not in r.text


@pytest.mark.parametrize(
    "u",
    [
        "https://a.example\\@evil.example/",
        "https://a.example@evil.example/",
        "//evil.example",
        "https:/evil.example",
        "javascript:alert(1)",
        "https://a.example/#x",
        "https://a.example/\t",
        "https://EVIL.example/",
        "https://a.example:99999/",
        "https://[::1]/",
        "http://a.example/",
        "https://a.example?",
        "https://münchen.example/",
        "https://a.example/%0d%0aX:1",
    ],
)
def test_urls(client, make_tenant, u):
    t = make_tenant()
    r = _register(client, t, url=u)
    print(repr(u), r.status_code)
    assert r.status_code in (201, 422)


def test_rate_headers_everywhere(client, make_tenant):
    t = make_tenant(scopes=["sessions:read"])
    for r in (
        client.get("/v1/verifications", headers=t.headers),
        client.get("/v1/verifications/x", headers=t.headers),
        client.post("/v1/verifications", json={}, headers=t.headers),
        client.post("/v1/verifications", json=create_body(), headers=t.headers),
    ):
        print(r.status_code, r.headers.get("RateLimit-Remaining"))
        assert "RateLimit-Limit" in r.headers


def test_mail_no_limit(client, make_tenant):
    t = make_tenant()
    c = create_session(client, t)
    client.post("/applicant/exchange", json={"token": c["hosted_url"].rsplit("/", 1)[1]})
    n = {"c": 0}

    class M:
        def send_code(self, *a):
            n["c"] += 1
            raise ap.MessageNotSent("X")

    old = client.app.state.vv.messenger
    client.app.state.vv.messenger = M()
    try:
        rs = [
            client.post("/applicant/contact/send", json={"channel": "email", "destination": "a@b.example"}).status_code
            for _ in range(40)
        ]
    finally:
        client.app.state.vv.messenger = old
    print("supplier calls", n["c"], set(rs))
    assert n["c"] <= 5


def test_too_old_for_another_try(client, make_tenant, settings, worker, owner):
    t = make_tenant()
    c = create_session(client, t)
    sid = c["session"]["id"]
    applicant_ready(client, c["hosted_url"], settings)
    run_capture(client, "face_no_match")
    drain(worker)
    v = _view(client, t, sid)
    owner.execute("UPDATE sessions SET created_at = now() - interval '15 days' WHERE id = %s", (sid,))
    body = {
        "expected_revision": v["revision"],
        "outcome": "action_required",
        "reason": "please take the photo again",
        "method": "evidence_review",
        "evidence_ids": [v["checks"][0]["id"]],
    }
    r = client.post(f"/v1/verifications/{sid}/decisions", headers={**t.headers, **idem()}, json=body)
    assert (r.status_code, r.json()["code"]) == (409, "retry_window_over")
    assert _view(client, t, sid)["state"] == "review_required"


def test_nul_is_refused_everywhere(client, make_tenant):
    t = make_tenant()
    with TestClient(client.app, raise_server_exceptions=False) as c:
        for path in ("/v1/verifications/ver_%00", "/v1/verifications?cursor=%00", "/v1/verifications?state=%00"):
            assert c.get(path, headers=t.headers).status_code == 400, path
        for field in ("external_reference", "policy_id", "document_type"):
            r = c.post("/v1/verifications", json=create_body(**{field: "a\x00b"}), headers={**t.headers, **idem()})
            assert r.status_code == 400, field
