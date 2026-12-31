"""Operator CLI (owner DSN). `vv-admin seed-dev` creates a synthetic tenant for local use only."""

from __future__ import annotations

import argparse
import json
import os

import psycopg
import psycopg.conninfo
from psycopg.rows import dict_row

from vv import auth, service
from vv.config import SERVICE_ROOT, load_settings
from vv.domain.coverage import CoverageRegistry
from vv.ids import new_id
from vv.migrate import apply_migrations

DEV_POLICY = {
    "id": "workforce_identity", "version": 1, "required_checks": ["government_id", "face_match", "liveness", "email"],
    "quality_retries": 2, "uncertain_action": "review_required", "coverage_version": "pilot_1",
    "retention_profile": "pilot_proposed_30d",
}

ADULT_POLICY = json.loads((SERVICE_ROOT / "config/policies/adult_identity.v1.json").read_text())

BY_HAND_POLICY = json.loads((SERVICE_ROOT / "config/policies/adult_identity_by_hand.v1.json").read_text())


def owner_conn(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, row_factory=dict_row)


def set_runtime_passwords(dsn: str, app_password: str, worker_password: str) -> None:
    """DEV/CI ONLY: give the runtime roles LOGIN with local passwords. Production uses IaC-managed roles."""
    with owner_conn(dsn) as conn:
        conn.execute(psycopg.sql.SQL("ALTER ROLE vv_app LOGIN PASSWORD {}").format(psycopg.sql.Literal(app_password)))
        conn.execute(psycopg.sql.SQL("ALTER ROLE vv_worker LOGIN PASSWORD {}").format(
            psycopg.sql.Literal(worker_password)))


def set_runtime_logins(owner_dsn: str, app_dsn: str, worker_dsn: str) -> None:
    """Give vv_app and vv_worker the passwords in their own connection strings. Used by the release task.

    Only a SCRAM verifier is sent, so a password never appears in the database's statement log.
    """
    with owner_conn(owner_dsn) as conn:
        for role, dsn in (("vv_app", app_dsn), ("vv_worker", worker_dsn)):
            info = psycopg.conninfo.conninfo_to_dict(dsn)
            if info.get("user") != role or len(info.get("password") or "") < 24:
                raise SystemExit(f"The connection string for {role} must name {role} and a password of 24 or more "
                                 "characters")
            verifier = conn.pgconn.encrypt_password(info["password"].encode(), role.encode(), b"scram-sha-256")
            conn.execute(psycopg.sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                psycopg.sql.Identifier(role), psycopg.sql.Literal(verifier.decode())))


def create_tenant(conn: psycopg.Connection, name: str, *, tenant_id: str | None = None,
                  regions: list[str] | None = None, monthly_cap: int = 100, message_cap: int = 50) -> str:
    tid = tenant_id or new_id("ten")
    conn.execute("INSERT INTO tenants (id, name, region_policy, monthly_session_cap, daily_message_cap) "
                 "VALUES (%s,%s,%s,%s,%s)", (tid, name, regions or ["synthetic"], monthly_cap, message_cap))
    return tid


def add_member(conn: psycopg.Connection, tenant_id: str, subject: str, role: str) -> str:
    mid = new_id("mem")
    conn.execute("INSERT INTO memberships (tenant_id, id, user_subject, role) VALUES (%s,%s,%s,%s)",
                 (tenant_id, mid, subject, role))
    return mid


def seed_dev(dsn: str) -> dict:
    settings = load_settings()
    if not settings.is_non_production:
        raise SystemExit("seed-dev is only available in development/test/ci")
    coverage = CoverageRegistry.load(settings.coverage_path)
    with owner_conn(dsn) as conn:
        tid = create_tenant(conn, "Synthetic Recruitment Ltd (demo)")
        add_member(conn, tid, "email|owner@synthetic.example", "owner")
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tid,))
        service.create_policy_draft(conn, tid, DEV_POLICY)
        service.publish_policy(conn, tid, DEV_POLICY["id"], 1, coverage, settings.session_price_minor)
        for policy in (ADULT_POLICY, BY_HAND_POLICY):
            service.create_policy_draft(conn, tid, policy)
            service.publish_policy(conn, tid, policy["id"], 1, coverage, settings.session_price_minor)
        _, raw = auth.create_api_key(conn, settings.hmac_pepper, settings.environment, tid,
                                     sorted(auth.API_SCOPES), "dev seed", "vv-admin")
    with owner_conn(dsn) as conn:
        conn.execute("INSERT INTO platform_operators (id, subject, display_name, role) VALUES "
                     "('pop_dev_admin', 'platform-admin@synthetic.example', 'Platform Admin', 'platform_admin'), "
                     "('pop_dev_ops', 'ops@synthetic.example', 'Operations', 'operations') ON CONFLICT DO NOTHING")
    return {"tenant_id": tid, "owner_subject": "email|owner@synthetic.example",
            "owner_email": "owner@synthetic.example", "api_key": raw,
            "platform_admin_subject": "platform-admin@synthetic.example",
            "note": "Synthetic development tenant. The API key is shown once."}


DEMO_CASES = [  # (reference, scenario or None for "sent, not started")
    ("NR-1041", "all_pass"), ("NR-1042", "all_pass"), ("NR-1043", "liveness_inconclusive"),
    ("NR-1044", "all_pass"), ("NR-1045", "face_no_match"), ("NR-1046", "all_pass"), ("NR-1047", "low_quality"),
    ("NR-1048", "liveness_inconclusive"), ("NR-1049", "all_pass"), ("NR-1050", None), ("NR-1051", "all_pass"),
    ("NR-1052", None), ("NR-1053", "document_expired"), ("NR-1054", "all_pass"),
]


def seed_demo(dsn: str) -> dict:
    """Synthetic demo tenant driven through the real API and worker (dummy provider; no real data)."""
    from fastapi.testclient import TestClient

    from vv.api.app import create_app
    from vv.worker import Worker

    settings = load_settings()
    if not settings.is_non_production:
        raise SystemExit("seed-demo is only available in development/test/ci")
    coverage = CoverageRegistry.load(settings.coverage_path)
    with owner_conn(dsn) as conn:
        tid = create_tenant(conn, "Northstar Recruitment (demo)", monthly_cap=500)
        add_member(conn, tid, "email|demo.owner@northstar.example", "owner")
        add_member(conn, tid, "email|demo.reviewer@northstar.example", "reviewer")
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tid,))
        service.create_policy_draft(conn, tid, DEV_POLICY)
        service.publish_policy(conn, tid, DEV_POLICY["id"], 1, coverage, settings.session_price_minor)
        for policy in (ADULT_POLICY, BY_HAND_POLICY):
            service.create_policy_draft(conn, tid, policy)
            service.publish_policy(conn, tid, policy["id"], 1, coverage, settings.session_price_minor)
        _, key = auth.create_api_key(conn, settings.hmac_pepper, settings.environment, tid, sorted(auth.API_SCOPES),
                                     "demo", "vv-admin")
    app = create_app(settings)
    worker = Worker(settings)
    hdr = {"Authorization": f"Bearer {key}"}
    for i, (ref, scenario) in enumerate(DEMO_CASES):
        with TestClient(app) as c:
            r = c.post("/v1/verifications", headers={**hdr, "Idempotency-Key": f"demo-seed-{tid}-{i:03d}"},
                       json={"external_reference": ref, "policy_id": "workforce_identity", "policy_version": 1,
                             "country": "ZZ", "document_type": "passport" if i % 3 else "driving_licence"})
            if scenario is None:
                continue
            c.post("/applicant/exchange", json={"token": r.json()["hosted_url"].rsplit("/", 1)[1]})
            c.post("/applicant/notice", json={"notice_version": "notice-synthetic-1"})
            c.post("/applicant/contact/send", json={"channel": "email", "destination": f"{ref.lower()}@demo.example"})
            c.post("/applicant/contact/verify", json={"code": app.state.vv.messenger.last_sent})
            att = c.post("/applicant/attempts").json()
            c.post("/dummy-provider/capture", json={"capture_token": att["capture_token"], "scenario": scenario})
            c.post(f"/applicant/attempts/{att['attempt_id']}/submitted")
        for _ in range(3):
            worker.run_once()
    worker.close()
    return {"tenant_id": tid, "owner_email": "demo.owner@northstar.example",
            "reviewer_email": "demo.reviewer@northstar.example", "api_key": key, "cases": len(DEMO_CASES),
            "note": "Synthetic demo data only. The API key is shown once."}


def main() -> None:
    parser = argparse.ArgumentParser(prog="vv-admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("release", help="Migrate, then set the runtime logins from VV_APP_DSN and VV_WORKER_DSN")
    roles = sub.add_parser("dev-roles")
    roles.add_argument("--app-password", default=os.environ.get("VV_APP_PASSWORD", "vv_app_local"))
    roles.add_argument("--worker-password", default=os.environ.get("VV_WORKER_PASSWORD", "vv_worker_local"))
    sub.add_parser("seed-dev")
    sub.add_parser("seed-demo", help="Synthetic 'Northstar Recruitment (demo)' tenant with cases in every state")
    sub.add_parser("replay-tombstones", help="Re-apply all deletions after a backup restore (run before serving)")
    rex = sub.add_parser("recovery-exercise", help="Restore into an isolated copy, verify, measure, destroy")
    rex.add_argument("--report-dir", default="../../docs/evidence/recovery")
    args = parser.parse_args()
    import logging
    import sys

    import vv.log  # noqa: F401 - create the handler now, then point it at stderr
    for h in logging.getLogger("vv").handlers:  # keep stdout clean for JSON output
        if isinstance(h, logging.StreamHandler):
            h.setStream(sys.stderr)
    dsn = os.environ.get("VV_OWNER_DSN")
    if not dsn:
        raise SystemExit("VV_OWNER_DSN is required")
    if args.cmd == "migrate":
        print(json.dumps({"applied": apply_migrations(dsn)}))
    elif args.cmd == "release":
        applied = apply_migrations(dsn)
        set_runtime_logins(dsn, os.environ["VV_APP_DSN"], os.environ["VV_WORKER_DSN"])
        print(json.dumps({"applied": applied, "runtime_logins": "set"}))
    elif args.cmd == "dev-roles":
        if load_settings(role="tool").is_non_production is False:
            raise SystemExit("dev-roles is only available in development/test/ci")
        set_runtime_passwords(dsn, args.app_password, args.worker_password)
        print(json.dumps({"status": "ok"}))
    elif args.cmd == "replay-tombstones":
        from vv.deletion import replay_tombstones
        from vv.evidence import make_store
        from vv.tombstones import make_log
        s = load_settings(role="tool")
        print(json.dumps({"replayed": replay_tombstones(dsn, make_store(s), make_log(s))}))
    elif args.cmd == "recovery-exercise":
        from pathlib import Path

        from vv.evidence import make_store
        from vv.recovery import run_exercise
        from vv.tombstones import make_log
        s = load_settings(role="tool")
        report = run_exercise(dsn, make_store(s), log=make_log(s))
        out = Path(args.report_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{report['started_at'][:19].replace(':', '')}.json"
        path.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({"passed": report["passed"], "report": str(path),
                          "rto_seconds": report["measured_rto_seconds"]}))
    elif args.cmd == "seed-demo":
        print(json.dumps(seed_demo(dsn), indent=2))
    elif args.cmd == "seed-dev":
        print(json.dumps(seed_dev(dsn), indent=2))
