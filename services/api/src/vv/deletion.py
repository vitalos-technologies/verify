"""Subject deletion lifecycle (VV-009, 06_data_model §Lifecycle, AT-09).

requested -> (on_hold) -> in_progress -> primary_deleted -> awaiting_backup_expiry -> complete
                                                    \\-> error (supplier deletion failing; escalate)

- Access to the subject's evidence is blocked and open sessions are cancelled at request time.
- Primary redaction, supplier deletion (with receipts and asynchronous confirmation) and backup
  expiry are tracked separately. An HTTP 2xx from a supplier is not completion.
- A tombstone records what must be re-applied after any backup restore (replay_tombstones).
- Decisions, checks and audit rows hold no direct identifiers and stay as minimal audit.
"""

from __future__ import annotations

import psycopg
from psycopg.rows import dict_row

from vv import expected_dates
from vv.db import Database
from vv.errors import ApiError, conflict, not_found
from vv.ids import new_id
from vv.log import log
from vv.providers.base import ProviderAdapter, ProviderUnavailable
from vv.service import audit, emit, erase_stored_answers, transition

BACKUP_RETENTION_DAYS = 35  # owner-approved (10 Nov 2026); must match the real backup policy once provisioned
SUPPLIER_MAX_ATTEMPTS = 5
CANCELLABLE = {"created", "in_progress", "action_required"}


def _view(conn, job: dict) -> dict:
    pending = []
    if job["primary_state"] != "done":
        pending.append("primary")
    for t in conn.execute("SELECT provider, provider_reference, state FROM deletion_supplier_targets WHERE "
                          "tenant_id = %s AND deletion_id = %s ORDER BY provider, provider_reference",
                          (job["tenant_id"], job["id"])):
        if t["state"] != "confirmed":
            pending.append(f"supplier:{t['provider']}")
    if job["state"] != "complete":
        pending.append("backups")
    return {"id": job["id"], "state": job["state"], "pending_targets": sorted(set(pending))}


def _set_state(conn, job: dict, state: str, extra: str = "", params: tuple = ()) -> dict:
    row = conn.execute(
        f"UPDATE deletion_jobs SET state = %s, version = version + 1, updated_at = now(){extra} "  # noqa: S608
        "WHERE tenant_id = %s AND id = %s AND version = %s RETURNING *",
        (state, *params, job["tenant_id"], job["id"], job["version"])).fetchone()
    if row is None:
        raise conflict("revision.stale", "Deletion changed concurrently.")
    emit(conn, row["tenant_id"], "deletion.updated", row["id"], row["version"], {"state": state, "reason_codes": []})
    return row


def _active_hold(conn, tenant_id: str, subject_id: str) -> bool:
    return conn.execute("SELECT 1 FROM legal_holds WHERE tenant_id = %s AND subject_id = %s AND released_at IS NULL "
                        "AND expires_at > now()", (tenant_id, subject_id)).fetchone() is not None


def request_deletion(conn, *, tenant_id: str, actor_id: str, body: dict, request_id: str) -> tuple[int, dict]:
    ref = body["subject_id"]
    subject = conn.execute("SELECT * FROM subjects WHERE tenant_id = %s AND (id = %s OR external_reference = %s) "
                           "FOR UPDATE", (tenant_id, ref, ref)).fetchone()
    if subject is None:
        raise not_found()
    if conn.execute("SELECT 1 FROM deletion_jobs WHERE tenant_id = %s AND subject_id = %s AND state <> 'complete'",
                    (tenant_id, subject["id"])).fetchone():
        raise conflict("deletion_in_progress", "A deletion for this subject is already in progress.")
    job_id = new_id("del")
    sessions = list(conn.execute("SELECT * FROM sessions WHERE tenant_id = %s AND subject_id = %s FOR UPDATE",
                                 (tenant_id, subject["id"])))
    state = "on_hold" if _active_hold(conn, tenant_id, subject["id"]) else "requested"
    job = conn.execute(
        "INSERT INTO deletion_jobs (tenant_id, id, subject_id, reason, controller_authorisation_reference, state, "
        "requested_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (tenant_id, job_id, subject["id"], body["reason"], body["controller_authorisation_reference"], state,
         actor_id)).fetchone()
    conn.execute("INSERT INTO deletion_tombstones (tenant_id, subject_id, deletion_id, session_ids) "
                 "VALUES (%s,%s,%s,%s)", (tenant_id, subject["id"], job_id, [s["id"] for s in sessions]))
    # Deny new evidence access immediately, even while a legal hold delays erasure.
    conn.execute("UPDATE sessions SET evidence_access_blocked_at = coalesce(evidence_access_blocked_at, now()) "
                 "WHERE tenant_id = %s AND subject_id = %s", (tenant_id, subject["id"]))
    conn.execute("UPDATE applicant_sessions SET expires_at = least(expires_at, now()) WHERE tenant_id = %s AND "
                 "session_id = ANY(%s)", (tenant_id, [s["id"] for s in sessions]))
    for s in sessions:
        if s["state"] in CANCELLABLE:
            transition(conn, s, "cancelled", ["subject.deletion_requested"])
        elif s["state"] == "review_required":
            from vv.by_hand import close_unanswerable
            close_unanswerable(conn, tenant_id, s["id"], deleted=True)
        for a in conn.execute("SELECT provider, provider_reference FROM attempts WHERE tenant_id = %s AND "
                              "session_id = %s AND provider_reference IS NOT NULL", (tenant_id, s["id"])):
            conn.execute("INSERT INTO deletion_supplier_targets (tenant_id, deletion_id, provider, provider_reference) "
                         "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                         (tenant_id, job_id, a["provider"], a["provider_reference"]))
    emit(conn, tenant_id, "deletion.updated", job_id, 1, {"state": state, "reason_codes": []})
    audit(conn, tenant_id, "api_key", actor_id, "deletion.request", "subject", subject["id"],
          reason=body["controller_authorisation_reference"], request_id=request_id)
    return 202, _view(conn, job)


def get_deletion(conn, tenant_id: str, deletion_id: str) -> dict:
    job = conn.execute("SELECT * FROM deletion_jobs WHERE tenant_id = %s AND id = %s",
                       (tenant_id, deletion_id)).fetchone()
    if job is None:
        raise not_found()
    return _view(conn, job)


def place_legal_hold(conn, tenant_id: str, subject_id: str, owner: str, reason: str, days: int) -> str:
    if not owner or len(reason) < 10 or not 1 <= days <= 365:
        raise ApiError(400, "invalid_hold", "A hold needs an owner, a lawful reason and an expiry of 1-365 days.")
    hold_id = new_id("hold")
    conn.execute("INSERT INTO legal_holds (tenant_id, id, subject_id, owner, reason, expires_at) "
                 "VALUES (%s,%s,%s,%s,%s, now() + make_interval(days => %s))",
                 (tenant_id, hold_id, subject_id, owner, reason, days))
    return hold_id


def _subject_sessions(conn, tenant_id: str, subject_id: str) -> list[str]:
    return [r["id"] for r in conn.execute("SELECT id FROM sessions WHERE tenant_id = %s AND subject_id = %s",
                                          (tenant_id, subject_id))]


def _block_access(conn, tenant_id: str, subject_id: str) -> list[str]:
    """Non-destructive: deny evidence access and end applicant sessions for every session of the subject."""
    ids = _subject_sessions(conn, tenant_id, subject_id)
    conn.execute("UPDATE sessions SET evidence_access_blocked_at = coalesce(evidence_access_blocked_at, now()) "
                 "WHERE tenant_id = %s AND id = ANY(%s)", (tenant_id, ids))
    conn.execute("UPDATE applicant_sessions SET expires_at = least(expires_at, now()) WHERE tenant_id = %s "
                 "AND session_id = ANY(%s)", (tenant_id, ids))
    return ids


def _redact_primary(conn, tenant_id: str, subject_id: str, session_ids: list[str] | None = None, store=None) -> None:
    """Redacts by SUBJECT, so sessions created after the request are covered too (verifier finding D-B)."""
    conn.execute("SELECT 1 FROM subjects WHERE tenant_id = %s AND id = %s FOR UPDATE", (tenant_id, subject_id))
    ids = _block_access(conn, tenant_id, subject_id)
    if store is not None:
        from vv.evidence import delete_for_sessions
        delete_for_sessions(conn, store, tenant_id, ids)
    expected_dates.erase(conn, tenant_id, ids)
    erase_stored_answers(conn, tenant_id, ids)
    conn.execute("UPDATE subjects SET external_reference = 'deleted:' || id, deleted_at = coalesce(deleted_at, now()) "
                 "WHERE tenant_id = %s AND id = %s", (tenant_id, subject_id))
    conn.execute("UPDATE sessions SET external_reference = 'deleted' WHERE tenant_id = %s AND id = ANY(%s)",
                 (tenant_id, ids))
    conn.execute("UPDATE contact_challenges SET destination_hash = 'deleted', code_hash = 'deleted' "
                 "WHERE tenant_id = %s AND session_id = ANY(%s)", (tenant_id, ids))
    conn.execute("UPDATE provider_events SET raw_body = NULL WHERE tenant_id = %s AND session_id = ANY(%s)",
                 (tenant_id, ids))


def export_tombstones(worker_db: Database, log, limit: int = 100) -> int:
    """Copies deletion state to the external tombstone log (outside DB backups). Idempotent per version."""
    with worker_db.system_tx() as conn:
        rows = list(conn.execute("SELECT tenant_id, id FROM deletion_jobs WHERE state <> 'complete' "
                                 "AND exported_version < version LIMIT %s", (limit,)))
    for r in rows:
        with worker_db.tenant_tx(r["tenant_id"]) as conn:
            j = conn.execute("SELECT * FROM deletion_jobs WHERE tenant_id = %s AND id = %s FOR UPDATE",
                             (r["tenant_id"], r["id"])).fetchone()
            log.put({"tenant_id": j["tenant_id"], "subject_id": j["subject_id"], "deletion_id": j["id"],
                     "state": j["state"], "version": j["version"],
                     "requested_at": j["created_at"].isoformat()})
            conn.execute("UPDATE deletion_jobs SET exported_version = %s WHERE tenant_id = %s AND id = %s",
                         (j["version"], r["tenant_id"], r["id"]))
    return len(rows)


def advance_deletions(worker_db: Database, providers: dict[str, ProviderAdapter], limit: int = 50,
                      store=None) -> int:
    with worker_db.system_tx() as conn:
        # New requests come first, and a job that only waits for a date, a hold or a supplier never blocks the others.
        rows = list(conn.execute("SELECT tenant_id, id FROM deletion_jobs WHERE state <> 'complete' "
                                 "AND NOT (state = 'awaiting_backup_expiry' AND backup_expires_at > now()) "
                                 "ORDER BY state IN ('requested', 'in_progress') DESC, random() LIMIT %s", (limit,)))
    for r in rows:
        try:
            _advance_one(worker_db, providers, r["tenant_id"], r["id"], store)
        except ApiError:
            continue  # concurrent change; retried next cycle
    return len(rows)


def _advance_one(db: Database, providers: dict[str, ProviderAdapter], tenant_id: str, deletion_id: str,
                 store=None) -> None:
    with db.tenant_tx(tenant_id) as conn:
        job = conn.execute("SELECT * FROM deletion_jobs WHERE tenant_id = %s AND id = %s FOR UPDATE SKIP LOCKED",
                           (tenant_id, deletion_id)).fetchone()
        if job is None:
            return
        if job["state"] in ("requested", "on_hold"):
            if _active_hold(conn, tenant_id, job["subject_id"]):
                if job["state"] == "requested":
                    _set_state(conn, job, "on_hold")
                return
            job = _set_state(conn, job, "in_progress")
        if job["primary_state"] != "done":
            tomb = conn.execute("SELECT session_ids FROM deletion_tombstones WHERE tenant_id = %s AND deletion_id = %s",
                                (tenant_id, deletion_id)).fetchone()
            _redact_primary(conn, tenant_id, job["subject_id"], tomb["session_ids"], store)
            conn.execute("UPDATE deletion_jobs SET primary_state = 'done' WHERE tenant_id = %s AND id = %s",
                         (tenant_id, deletion_id))
            job = dict(job, primary_state="done")
            if job["state"] == "in_progress":
                job = _set_state(conn, job, "primary_deleted")
        targets = list(conn.execute("SELECT * FROM deletion_supplier_targets WHERE tenant_id = %s AND deletion_id = %s "
                                    "AND state <> 'confirmed'", (tenant_id, deletion_id)))

    # Supplier calls happen outside database transactions.
    results: list[tuple[dict, str, str | None]] = []
    for t in targets:
        provider = providers.get(t["provider"])
        try:
            if provider is None:
                raise ProviderUnavailable("adapter not loaded")
            if t["state"] in ("pending", "error"):
                receipt = provider.request_deletion(t["provider_reference"], correlation_id=deletion_id)
                results.append((t, "requested", receipt))
            elif provider.deletion_confirmed(t["provider_reference"], correlation_id=deletion_id):
                results.append((t, "confirmed", t["receipt"]))
        except ProviderUnavailable:
            results.append((t, "error", t["receipt"]))

    with db.tenant_tx(tenant_id) as conn:
        job = conn.execute("SELECT * FROM deletion_jobs WHERE tenant_id = %s AND id = %s FOR UPDATE",
                           (tenant_id, deletion_id)).fetchone()
        for t, state, receipt in results:
            conn.execute("UPDATE deletion_supplier_targets SET state = %s, receipt = %s, attempts = attempts + 1, "
                         "updated_at = now() WHERE tenant_id = %s AND deletion_id = %s AND provider = %s AND "
                         "provider_reference = %s", (state, receipt, tenant_id, deletion_id, t["provider"],
                                                     t["provider_reference"]))
        failing = conn.execute("SELECT count(*) AS n FROM deletion_supplier_targets WHERE tenant_id = %s AND "
                               "deletion_id = %s AND state = 'error' AND attempts >= %s",
                               (tenant_id, deletion_id, SUPPLIER_MAX_ATTEMPTS)).fetchone()["n"]
        open_targets = conn.execute("SELECT count(*) AS n FROM deletion_supplier_targets WHERE tenant_id = %s AND "
                                    "deletion_id = %s AND state <> 'confirmed'",
                                    (tenant_id, deletion_id)).fetchone()["n"]
        if failing and job["state"] != "error":
            _set_state(conn, job, "error", ", last_error = %s", ("supplier deletion failing; escalate",))
            log("deletion.escalate", tenant_id=tenant_id, state="error")
            return
        if job["state"] in ("primary_deleted", "error") and open_targets == 0 and job["primary_state"] == "done":
            job = _set_state(conn, job, "awaiting_backup_expiry",
                             ", backup_expires_at = now() + make_interval(days => %s)", (BACKUP_RETENTION_DAYS,))
        if job["state"] == "awaiting_backup_expiry" and conn.execute(
                "SELECT %s::timestamptz <= now() AS due", (job["backup_expires_at"],)).fetchone()["due"]:
            _set_state(conn, job, "complete")


def replay_tombstones(owner_dsn: str, store=None, log=None) -> dict:
    """After restoring a backup, re-apply deletions BEFORE serving traffic (18_operations §Recovery, AT-09).

    Sources: the external tombstone log (covers deletions newer than the backup, D-A) plus any tombstones in
    the restored database. Subjects under an active legal hold, or whose job was on hold, only have access
    blocked: nothing is destroyed (D-C). Deletion jobs missing from the restore are re-created so the
    worker resumes supplier and backup tracking.
    """
    entries: dict[tuple[str, str], dict] = {}
    for e in (log.all() if log is not None else []):
        entries[(e["tenant_id"], e["deletion_id"])] = e
    redacted = held = missing = 0
    with psycopg.connect(owner_dsn, row_factory=dict_row) as conn:
        for t in conn.execute("SELECT t.*, j.state FROM deletion_tombstones t LEFT JOIN deletion_jobs j ON "
                              "j.tenant_id = t.tenant_id AND j.id = t.deletion_id").fetchall():
            entries.setdefault((t["tenant_id"], t["deletion_id"]), {
                "tenant_id": t["tenant_id"], "subject_id": t["subject_id"], "deletion_id": t["deletion_id"],
                "state": t["state"]})
        for e in entries.values():
            tid, sid = e["tenant_id"], e["subject_id"]
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tid,))
            if conn.execute("SELECT 1 FROM subjects WHERE tenant_id = %s AND id = %s", (tid, sid)).fetchone() is None:
                missing += 1  # subject created after the backup: nothing restored to delete
                continue
            ids = _subject_sessions(conn, tid, sid)
            conn.execute("INSERT INTO deletion_tombstones (tenant_id, subject_id, deletion_id, session_ids) "
                         "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (tid, sid, e["deletion_id"], ids))
            conn.execute("INSERT INTO deletion_jobs (tenant_id, id, subject_id, reason, "
                         "controller_authorisation_reference, state, requested_by) VALUES "
                         "(%s,%s,%s,'re-applied after restore','tombstone-log',%s,'recovery') ON CONFLICT DO NOTHING",
                         (tid, e["deletion_id"], sid, "on_hold" if e.get("state") == "on_hold" else "in_progress"))
            hold = e.get("state") == "on_hold" or _active_hold(conn, tid, sid)
            if hold:
                _block_access(conn, tid, sid)
                held += 1
            else:
                _redact_primary(conn, tid, sid, store=store)
                redacted += 1
        conn.commit()
    return {"entries": len(entries), "redacted": redacted, "held": held, "subject_not_in_restore": missing}
