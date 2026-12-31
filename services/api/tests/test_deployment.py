"""What a deployed copy needs: separate logins, no mock, a mailer that fails safely. Fakes only; no AWS."""

from __future__ import annotations

import logging
from dataclasses import replace

import psycopg
import pytest
from conftest import APP_DSN, OWNER_DSN, WORKER_DSN, create_session, fake_resolver
from fastapi.testclient import TestClient

from vv.api.app import create_app
from vv.applicant import SesMessenger
from vv.config import load_settings

KEY = "A" * 43
ADDRESS = "canary.ses@synthetic.example"


@pytest.fixture()
def staging(monkeypatch):
    for name in ("VV_APP_DSN", "VV_WORKER_DSN", "VV_OWNER_DSN", "VV_DUMMY_PROVIDER_SECRET", "VV_EVIDENCE_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {"VV_ENV": "staging", "VV_DATA_KEY": KEY, "VV_HMAC_PEPPER": KEY,
                        "VV_HOSTED_BASE_URL": "https://verify.example",
                        "VV_CONSOLE_BASE_URL": "https://verify.example"}.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_each_process_starts_with_its_own_login_only(staging):
    staging.setenv("VV_WORKER_DSN", WORKER_DSN)
    assert load_settings(role="worker").worker_dsn == WORKER_DSN
    with pytest.raises(RuntimeError, match="VV_APP_DSN"):
        load_settings()  # the API must not fall back to the worker's login
    staging.delenv("VV_WORKER_DSN")
    staging.setenv("VV_APP_DSN", APP_DSN)
    assert load_settings().app_dsn == APP_DSN


def test_worker_does_not_borrow_the_api_login(staging):
    staging.setenv("VV_APP_DSN", APP_DSN)
    with pytest.raises(RuntimeError, match="VV_WORKER_DSN"):
        load_settings(role="worker")


@pytest.mark.parametrize("name", ["VV_HOSTED_BASE_URL", "VV_CONSOLE_BASE_URL"])
def test_links_never_point_at_localhost(staging, name):
    staging.setenv("VV_APP_DSN", APP_DSN)
    for value in ("", "http://verify.example"):
        staging.setenv(name, value)
        with pytest.raises(RuntimeError, match=name):
            load_settings()


@pytest.mark.parametrize("missing", ["VV_DATA_KEY", "VV_HMAC_PEPPER"])
def test_real_keys_are_required(staging, missing):
    staging.setenv("VV_APP_DSN", APP_DSN)
    staging.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        load_settings()


def test_staging_has_no_mock_and_no_development_routes(staging, settings):
    staging.setenv("VV_APP_DSN", APP_DSN)
    staging.setenv("VV_EVIDENCE_BUCKET", "synthetic-bucket")
    staging.setenv("VV_EVIDENCE_KMS_KEY_ID", "synthetic-key")
    staging.delenv("VV_EMAIL_FROM", raising=False)
    staging.setenv("AWS_EC2_METADATA_DISABLED", "true")
    s = load_settings()
    assert s.dummy_provider_secret == b""
    app = create_app(s, resolver=fake_resolver)
    assert app.state.vv.providers == {} and app.state.vv.messenger is None
    with TestClient(app) as c:
        assert c.get("/healthz").json() == {"status": "ok", "environment": "staging"}
        for path in ("/dummy-provider/capture", "/console/dev-login", "/platform/dev-login", "/callbacks/dummy"):
            assert c.post(path, json={}).status_code == 404, path


def test_release_task_sets_the_runtime_logins():
    from vv.admin import set_runtime_logins
    long = "x" * 30
    try:
        set_runtime_logins(OWNER_DSN, APP_DSN.replace("vv_app_local", long),
                           WORKER_DSN.replace("vv_worker_local", long))
        with psycopg.connect(APP_DSN.replace("vv_app_local", long)) as conn:
            assert conn.execute("SELECT current_user").fetchone()[0] == "vv_app"
        for app_dsn in (APP_DSN, APP_DSN.replace("vv_app:", "vv_owner:").replace("vv_app_local", long)):
            with pytest.raises(SystemExit):  # weak password, or the owner passed off as the runtime role
                set_runtime_logins(OWNER_DSN, app_dsn, WORKER_DSN)
    finally:
        from vv.admin import set_runtime_passwords
        set_runtime_passwords(OWNER_DSN, "vv_app_local", "vv_worker_local")


class _Ses:
    def __init__(self, fail: bool = False) -> None:
        self.fail, self.sent = fail, []

    def send_email(self, **kw) -> None:
        if self.fail:
            raise RuntimeError(f"MessageRejected: Email address is not verified: {kw['Destination']['ToAddresses']}")
        self.sent.append(kw)


@pytest.fixture()
def ses_app(settings):
    app = create_app(replace(settings), resolver=fake_resolver)
    ses = _Ses()
    app.state.vv.messenger = SesMessenger("no-reply@verify.example", client=ses)
    return app, ses


def test_code_that_cannot_be_sent_costs_no_try_and_leaks_nothing(ses_app, make_tenant, owner, caplog):
    caplog.set_level(logging.INFO, logger="vv")
    app, ses = ses_app
    t = make_tenant()
    with TestClient(app) as c:
        created = create_session(c, t)
        c.post("/applicant/exchange", json={"token": created["hosted_url"].rsplit("/", 1)[1]})
        body = {"channel": "email", "destination": ADDRESS}
        ses.fail = True
        r = c.post("/applicant/contact/send", json=body)
        assert (r.status_code, r.json()["code"]) == (503, "messaging_unavailable") and ADDRESS not in r.text
        for table in ("contact_challenges", "usage_events"):
            n = owner.execute(f"SELECT count(*) AS n FROM {table} WHERE tenant_id = %s AND id NOT IN (SELECT id FROM "
                              "usage_events WHERE charge_type = 'reservation')", (t.id,)).fetchone()["n"]
            assert n == 0, table
        ses.fail = False
        assert c.post("/applicant/contact/send", json=body).status_code == 200  # no waiting time either
    assert ses.sent[0]["Destination"] == {"ToAddresses": [ADDRESS]}
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "message.not_sent" in text and ADDRESS not in text


def test_failed_sign_in_mail_does_not_show_who_has_access(ses_app, make_tenant):
    app, ses = ses_app
    t = make_tenant()
    address = f"known.{t.id}@synthetic.example"
    with psycopg.connect(OWNER_DSN) as conn:
        conn.execute("UPDATE memberships SET user_subject = %s WHERE id = %s", (f"email|{address}", t.owner_membership))
    ses.fail = True
    with TestClient(app) as c:
        known = c.post("/console/magic/start", json={"email": address})
        unknown = c.post("/console/magic/start", json={"email": "unknown@synthetic.example"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json() == {"status": "sent_if_valid"}


def test_migrating_a_database_that_is_not_utf8_says_so():
    from psycopg.conninfo import make_conninfo

    from vv.migrate import apply_migrations
    name = "vv_test_ascii"
    with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name} ENCODING 'SQL_ASCII' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0")
        try:
            with pytest.raises(SystemExit, match="UTF8, not SQL_ASCII"):
                apply_migrations(make_conninfo(OWNER_DSN, dbname=name))
        finally:
            conn.execute(f"DROP DATABASE {name}")
