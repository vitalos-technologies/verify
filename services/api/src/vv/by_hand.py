"""Check by hand (IMP-32): photos from the applicant, answers from a reviewer, no machine result.

OFF outside development/test/ci. The capture adapter is loaded there only, the coverage matrix names no other
environment, and only synthetic documents are allowed until the owner's DPIA is done and the owner switches it on.
"""

from __future__ import annotations

from datetime import UTC, datetime

from vv import evidence, expected_dates, photos
from vv.db import Database
from vv.domain.by_hand import ANSWERS, QUESTIONS, REVIEWER, contradicts, is_by_hand, photos_needed
from vv.domain.document_text import AGREES, LOOK_AGAIN, NOT_COMPARED, Unreadable, driver_number, machine_lines
from vv.domain.expectations import DATE_OF_BIRTH, age_on
from vv.errors import ApiError, conflict, not_found
from vv.ids import new_id
from vv.providers.base import AttemptHandle
from vv.service import (
    audit,
    evaluate_and_record,
    get_session,
    record_review_decision,
    release_reservation,
    required_checks,
    transition,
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
    """The photos that count. They stay until the worker erases them, which it doesn't do while a hold applies."""
    return {r["kind"]: r["id"] for r in conn.execute(
        "SELECT id, kind FROM evidence WHERE tenant_id = %s AND attempt_id = %s AND deleted_at IS NULL "
        "AND NOT replaced", (tenant_id, attempt_id))}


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
    added: str | None = None
    try:
        with db.tenant_tx(ctx.tenant_id) as conn:
            s = _open_attempt(conn, ctx, attempt_id)
            # The object of an earlier try is erased by the worker, so a storage failure cannot leave one behind.
            conn.execute("UPDATE evidence SET replaced = true, expires_at = now() WHERE tenant_id = %s AND "
                         "attempt_id = %s AND kind = %s AND deleted_at IS NULL AND NOT replaced",
                         (ctx.tenant_id, attempt_id, kind))
            evidence_id = new_id("evd")
            added = evidence.storage_key(ctx.tenant_id, ctx.session_id, evidence_id)
            evidence.store(conn, store, tenant_id=ctx.tenant_id, session_id=ctx.session_id, attempt_id=attempt_id,
                           kind=kind, data=jpeg, content_type="image/jpeg", evidence_id=evidence_id)
            have = live_photos(conn, ctx.tenant_id, attempt_id)
    except Exception:
        if added:  # rolled back: without a row nothing else would ever erase it
            store.delete(added)
        raise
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
        close_unanswerable(conn, ctx.tenant_id, s["id"])  # the expected date can be erased before the photos arrive


def _require_seen(conn, tenant_id: str, session_id: str, member: str, evidence_ids: list[str], *,
                  expected_date: bool) -> None:
    """The answers are the evidence, so whoever gives them must have opened everything they are about."""
    seen = {r["object_id"] for r in conn.execute(
        "SELECT object_id FROM audit_events WHERE tenant_id = %s AND actor_id = %s AND ((action = 'evidence.download' "
        "AND object_id = ANY(%s)) OR (action = 'expected_date.reveal' AND object_id = %s))",
        (tenant_id, member, evidence_ids, session_id))}
    if set(evidence_ids) - seen or (expected_date and session_id not in seen):
        raise conflict("evidence_not_seen", "Open every photo and the expected date of birth first.")


def store_answers(conn, *, data_key: bytes, tenant_id: str, session: dict, source: str, member: str,
                  answers: dict[str, str], outcome: str, request_id: str) -> list[str]:
    """Stores one check per question, made by this person, for a review or an appeal. Returns the check IDs."""
    s = session
    definition = _policy(conn, s)
    if not is_by_hand(definition):
        raise conflict("not_by_hand", "This verification is not checked by hand.")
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
        ids.append(new_id("chk"))
        conn.execute(
            "INSERT INTO checks (tenant_id, id, session_id, attempt_id, type, result, reasons, provider, "
            "observation_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, ids[-1], s["id"], attempt["id"], kind, ANSWERS[answers[kind]],
             [QUESTIONS[kind][answers[kind]]], REVIEWER, f"by_hand:{source}"))
    audit(conn, tenant_id, "console", member, "review.answers", "session", s["id"], request_id=request_id)
    return ids


def record_answers(conn, *, data_key: bytes, tenant_id: str, review: dict, member: str, answers: dict[str, str],
                   outcome: str, reason: str, expected_revision: int, request_id: str) -> dict:
    s = get_session(conn, tenant_id, review["session_id"], for_update=True)
    if s["version"] != expected_revision or s["state"] != "review_required":
        raise conflict("revision.stale", "The verification changed since you loaded it; reload and retry.")
    ids = store_answers(conn, data_key=data_key, tenant_id=tenant_id, session=s, source=review["id"], member=member,
                        answers=answers, outcome=outcome, request_id=request_id)
    _, view = record_review_decision(
        conn, tenant_id=tenant_id, session_id=s["id"], actor_id=member, request_id=request_id, actor_kind="console",
        answered_by_hand=True, body={"expected_revision": expected_revision, "outcome": outcome, "reason": reason,
                                     "method": "evidence_review", "evidence_ids": ids})
    return view


def _can_be_answered(conn, session: dict) -> bool:
    """Only the newest attempt counts: photos of an earlier try may go while the case is still open."""
    attempt = conn.execute("SELECT id FROM attempts WHERE tenant_id = %s AND session_id = %s ORDER BY sequence DESC "
                           "LIMIT 1", (session["tenant_id"], session["id"])).fetchone()
    if set(photos_needed(session["document_type"])) - set(live_photos(conn, session["tenant_id"], attempt["id"])):
        return False
    return DATE_OF_BIRTH not in required_checks(_policy(conn, session), session) or conn.execute(
        "SELECT 1 FROM expected_dates WHERE tenant_id = %s AND session_id = %s AND erased_at IS NULL",
        (session["tenant_id"], session["id"])).fetchone() is not None


def close_unanswerable(conn, tenant_id: str, session_id: str, *, deleted: bool = False) -> None:
    """Without the photos or the expected date nobody can answer. The case ends undecided and is not charged."""
    s = get_session(conn, tenant_id, session_id, for_update=True)
    if s["provider"] != ByHandCapture.name or s["state"] != "review_required":
        return
    if not deleted and _can_be_answered(conn, s):
        return
    state, reason = ("cancelled", "subject.deletion_requested") if deleted else ("expired", "session.expired")
    release_reservation(conn, transition(conn, s, state, [reason]))
    conn.execute("UPDATE reviews SET status = 'closed', closed_at = now(), lock_version = lock_version + 1 "
                 "WHERE tenant_id = %s AND session_id = %s AND status <> 'closed'", (tenant_id, session_id))


# ------------------------------------------------------------------ help with the text on a document (IMP-37, IMP-38)
def compare_text(conn, *, data_key: bytes, tenant_id: str, review: dict, member: str, body: dict,
                 request_id: str) -> dict:
    """Returns findings and records only their outcome. What was typed is dropped here."""
    s = get_session(conn, tenant_id, review["session_id"])
    if s["provider"] != ByHandCapture.name:
        raise conflict("not_by_hand", "This verification is not checked by hand.")
    kind, licence = body["kind"], s["document_type"] == "driving_licence"
    if (kind == "machine_lines") == licence:
        raise ApiError(422, "aid_not_applicable", "This help is for another type of document.")
    if kind == "licence_service":
        if body["agreed"] is None:
            raise ApiError(422, "aid_incomplete", "Say if the official record agreed.")
        findings = {"official_record": AGREES if body["agreed"] else LOOK_AGAIN}
    else:
        expected = expected_dates.read(conn, data_key, tenant_id, s["id"])
        given = {"surname": body["surname"], "given_names": body["given_names"], "expected_birth": expected}
        try:
            findings = driver_number(body["text"], **given) if licence else machine_lines(
                body["text"], today=datetime.now(UTC).date(), **given)
        except Unreadable as exc:
            raise ApiError(422, "text_unreadable", str(exc)) from None
    overall = next((o for o in (LOOK_AGAIN, AGREES) if o in findings.values()), NOT_COMPARED)
    audit(conn, tenant_id, "console", member, f"review.aid.{kind}", "session", s["id"], reason=overall,
          request_id=request_id)
    return {"findings": findings}
