"""The expected date of birth a customer sends with a verification: sealed, revealed only for a stated reason, erased.

It follows the evidence clock (evidence.RETENTION_DAYS), appeal and legal holds, and subject deletion. It never
appears in responses, webhooks, addresses, logs or errors; the only way to read it is an audited console reveal.
"""

from __future__ import annotations

from datetime import date

from vv import crypto
from vv.db import Database
from vv.errors import ApiError


def _aad(tenant_id: str, session_id: str) -> bytes:
    return f"expected_date|{tenant_id}|{session_id}".encode()


def store(conn, data_key: bytes, *, tenant_id: str, session_id: str, value: date, days: int,
          idempotency_key: str | None) -> None:
    conn.execute("INSERT INTO expected_dates (tenant_id, session_id, sealed, idempotency_key, expires_at) "
                 "VALUES (%s,%s,%s,%s, now() + make_interval(days => %s))",
                 (tenant_id, session_id, crypto.seal(data_key, value.isoformat().encode(),
                                                     _aad(tenant_id, session_id)), idempotency_key, days))


def read(conn, data_key: bytes, tenant_id: str, session_id: str) -> date | None:
    row = conn.execute("SELECT sealed FROM expected_dates WHERE tenant_id = %s AND session_id = %s "
                       "AND erased_at IS NULL", (tenant_id, session_id)).fetchone()
    if row is None:
        return None
    return date.fromisoformat(crypto.unseal(data_key, bytes(row["sealed"]), _aad(tenant_id, session_id)).decode())


def reveal(conn, data_key: bytes, *, tenant_id: str, session_id: str, member: str, role: str, reason: str,
           request_id: str) -> dict:
    from vv.evidence import require_case_access
    from vv.service import audit, get_session
    session = get_session(conn, tenant_id, session_id)
    require_case_access(conn, tenant_id, session_id, member, role, reason)
    value = None if session["evidence_access_blocked_at"] else read(conn, data_key, tenant_id, session_id)
    if value is None:
        raise ApiError(410, "evidence_unavailable", "This evidence has been deleted or access is blocked.")
    audit(conn, tenant_id, "console", member, "expected_date.reveal", "session", session_id, reason=reason.strip(),
          request_id=request_id)
    return {"expected_date_of_birth": value.isoformat()}


def erase(conn, tenant_id: str, session_ids: list[str]) -> int:
    """Erases the sealed date and the keyed digest of the request that carried it."""
    rows = conn.execute("UPDATE expected_dates SET sealed = NULL, erased_at = now() WHERE tenant_id = %s "
                        "AND session_id = ANY(%s) AND erased_at IS NULL RETURNING idempotency_key",
                        (tenant_id, session_ids)).fetchall()
    keys = [r["idempotency_key"] for r in rows if r["idempotency_key"]]
    conn.execute("UPDATE idempotency_keys SET request_digest = 'erased' WHERE tenant_id = %s "
                 "AND operation = 'createVerification' AND key = ANY(%s)", (tenant_id, keys))
    return len(rows)


def expire(worker_db: Database, limit: int = 200) -> int:
    from vv.by_hand import close_unanswerable
    from vv.evidence import is_held
    from vv.service import get_session
    with worker_db.system_tx() as conn:
        due = list(conn.execute("SELECT tenant_id, session_id FROM expected_dates WHERE erased_at IS NULL "
                                "AND expires_at < now() ORDER BY random() LIMIT %s", (limit,)))
    n = 0
    for r in due:
        with worker_db.tenant_tx(r["tenant_id"]) as conn:
            s = get_session(conn, r["tenant_id"], r["session_id"], for_update=True)
            if not is_held(conn, r["tenant_id"], s["subject_id"], s["appeal_hold_until"]):
                n += erase(conn, r["tenant_id"], [r["session_id"]])
                close_unanswerable(conn, r["tenant_id"], r["session_id"])
    return n
