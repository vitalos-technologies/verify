"""Check by hand (IMP-32): photos from the applicant, answers from a reviewer, no machine result.

OFF outside development/test/ci. The capture adapter is loaded there only, the coverage matrix names no other
environment, and only synthetic documents are allowed until the owner's DPIA is done and the owner switches it on.
"""

from __future__ import annotations

from datetime import UTC, datetime

from vv import evidence, expected_dates, photos
from vv.db import Database
from vv.domain.by_hand import ANSWERS, QUESTIONS, REVIEWER, contradicts, is_by_hand, photos_needed
from vv.domain.expectations import DATE_OF_BIRTH, age_on
from vv.errors import ApiError, conflict, not_found
from vv.ids import new_id
from vv.providers.base import AttemptHandle
from vv.service import (
    audit,
    evaluate_and_record,
    get_session,
    record_review_decision,
    required_checks,
)

UPLOADS_PER_MINUTE = 12


class ByHandCapture:
    """Takes the place of a supplier when an attempt starts. Nothing leaves the service, so there is no reference."""

    name = "by_hand"

    def __init__(self, environment: str) -> None:
        if environment not in {"development", "test", "ci"}:
            raise RuntimeError("The check by hand is disabled outside development/test/ci")

    def create_attempt(self, *, session_id: str, attempt_id: str, idempotency_key: str,
                       correlation_id: str) -> AttemptHandle:
        return AttemptHandle(None, "")


def _policy(conn, session: dict) -> dict:
    return conn.execute("SELECT definition FROM policies WHERE tenant_id = %s AND id = %s",
                        (session["tenant_id"], session["policy_row_id"])).fetchone()["definition"]


def live_photos(conn, tenant_id: str, attempt_id: str) -> dict[str, str]:
    return {r["kind"]: r["id"] for r in conn.execute(
        "SELECT id, kind FROM evidence WHERE tenant_id = %s AND attempt_id = %s AND deleted_at IS NULL "
        "AND expires_at > now()", (tenant_id, attempt_id))}


def _open_attempt(conn, ctx, attempt_id: str) -> dict:
    s = get_session(conn, ctx.tenant_id, ctx.session_id, for_update=True)
    a = conn.execute("SELECT * FROM attempts WHERE tenant_id = %s AND id = %s AND session_id = %s FOR UPDATE",
                     (ctx.tenant_id, attempt_id, ctx.session_id)).fetchone()
    if a is None or s["provider"] != ByHandCapture.name:
        raise not_found()
    expired = conn.execute("SELECT %s <= now() AS e", (s["expires_at"],)).fetchone()["e"]
    if s["state"] != "in_progress" or a["state"] != "capturing" or expired:
        raise conflict("session_not_active", "This verification cannot accept new photos.")
    return s


def add_photo(db: Database, store, ctx, attempt_id: str, kind: str, data: bytes) -> dict:
    with db.tenant_tx(ctx.tenant_id) as conn:  # cheap checks before any decoding
        s = _open_attempt(conn, ctx, attempt_id)
        if kind not in photos_needed(s["document_type"]):
            raise not_found()
    jpeg = photos.clean(data)
    with db.tenant_tx(ctx.tenant_id) as conn:
        s = _open_attempt(conn, ctx, attempt_id)
        old = conn.execute("UPDATE evidence SET deleted_at = now() WHERE tenant_id = %s AND attempt_id = %s AND "
                           "kind = %s AND deleted_at IS NULL RETURNING storage_key",
                           (ctx.tenant_id, attempt_id, kind)).fetchone()
        evidence.store(conn, store, tenant_id=ctx.tenant_id, session_id=ctx.session_id, attempt_id=attempt_id,
                       kind=kind, data=jpeg, content_type="image/jpeg")
        if old:
            store.delete(old["storage_key"])
        have = live_photos(conn, ctx.tenant_id, attempt_id)
    return {"photos_needed": photos_needed(s["document_type"]), "photos_received": sorted(have)}


def submit(db: Database, ctx, attempt_id: str) -> None:
    """Every photo is there: the case goes to a reviewer. Nothing is evaluated by a machine."""
    with db.tenant_tx(ctx.tenant_id) as conn:
        s = get_session(conn, ctx.tenant_id, ctx.session_id, for_update=True)
        if s["state"] == "review_required":
            return  # sent twice
        s = _open_attempt(conn, ctx, attempt_id)
        if set(photos_needed(s["document_type"])) - set(live_photos(conn, ctx.tenant_id, attempt_id)):
            raise conflict("photos_missing", "Add every photo first.")
        conn.execute("UPDATE attempts SET state = 'completed' WHERE tenant_id = %s AND id = %s",
                     (ctx.tenant_id, attempt_id))
        evaluate_and_record(conn, s)


def _require_seen(conn, tenant_id: str, session_id: str, member: str, evidence_ids: list[str], *,
                  expected_date: bool) -> None:
    """The answers are the evidence, so whoever gives them must have opened everything they are about."""
    seen = {r["object_id"] for r in conn.execute(
        "SELECT object_id FROM audit_events WHERE tenant_id = %s AND actor_id = %s AND ((action = 'evidence.download' "
        "AND object_id = ANY(%s)) OR (action = 'expected_date.reveal' AND object_id = %s))",
        (tenant_id, member, evidence_ids, session_id))}
    if set(evidence_ids) - seen or (expected_date and session_id not in seen):
        raise conflict("evidence_not_seen", "Open every photo and the expected date of birth first.")


def record_answers(conn, *, data_key: bytes, tenant_id: str, review: dict, member: str, answers: dict[str, str],
                   outcome: str, reason: str, expected_revision: int, request_id: str) -> dict:
    """Stores one check per question, made by this person, and the decision that rests on them."""
    s = get_session(conn, tenant_id, review["session_id"], for_update=True)
    definition = _policy(conn, s)
    if not is_by_hand(definition):
        raise conflict("not_by_hand", "This verification is not checked by hand.")
    if s["version"] != expected_revision or s["state"] != "review_required":
        raise conflict("revision.stale", "The verification changed since you loaded it; reload and retry.")
    wanted = [t for t in required_checks(definition, s) if t in QUESTIONS]
    if set(answers) != set(wanted):
        raise ApiError(422, "answers_incomplete", "Answer every question.")
    attempt = conn.execute("SELECT id FROM attempts WHERE tenant_id = %s AND session_id = %s ORDER BY sequence DESC "
                           "LIMIT 1", (tenant_id, s["id"])).fetchone()
    have = live_photos(conn, tenant_id, attempt["id"])
    if s["evidence_access_blocked_at"] is not None or set(photos_needed(s["document_type"])) - set(have):
        raise ApiError(410, "evidence_unavailable", "The photos were deleted. Create a new verification.")
    expected = expected_dates.read(conn, data_key, tenant_id, s["id"])
    if DATE_OF_BIRTH in wanted and expected is None:
        raise ApiError(410, "evidence_unavailable", "The expected date was deleted. Create a new verification.")
    _require_seen(conn, tenant_id, s["id"], member, sorted(have.values()), expected_date=DATE_OF_BIRTH in wanted)
    age = age_on(expected, datetime.now(UTC).date()) if expected else None
    if contradicts(answers, age, s["minimum_age"]):
        raise ApiError(422, "answers_contradict", "The date of birth and the age do not fit together. Check both.")
    if outcome == "approved" and any(a != "yes" for a in answers.values()):
        raise ApiError(422, "answers_do_not_allow", "Approve only when every answer is yes.")
    ids = []
    for kind in wanted:
        answer = answers[kind]
        ids.append(new_id("chk"))
        conn.execute(
            "INSERT INTO checks (tenant_id, id, session_id, attempt_id, type, result, reasons, provider, "
            "observation_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, ids[-1], s["id"], attempt["id"], kind, ANSWERS[answer], [QUESTIONS[kind][answer]], REVIEWER,
             f"by_hand:{review['id']}"))
    audit(conn, tenant_id, "console", member, "review.answers", "session", s["id"], request_id=request_id)
    _, view = record_review_decision(
        conn, tenant_id=tenant_id, session_id=s["id"], actor_id=member, request_id=request_id, actor_kind="console",
        answered_by_hand=True, body={"expected_revision": expected_revision, "outcome": outcome, "reason": reason,
                                     "method": "evidence_review", "evidence_ids": ids})
    return view
