"""Didit adapter skeleton. NOT CONNECTED: no contract, no account, no key, and never called against the real service.

Written from the supplier's public documentation (read 31 December 2026) to show that the candidate fits
ProviderAdapter. The API and the worker do not load it, and no coverage entry names it. Before it can be switched on
it needs a signed agreement, the supplier's own test results, sandbox answers in place of the hand-written fixtures in
tests/fixtures/didit/, the capture page wired to `capture_url`, the photo download, and the owner's approval.

Rules kept here:
- A callback only says "look again": the result is always fetched (IMP-09).
- `pass` only on an explicit approval without open warnings. Anything unknown is "not known" or "try later",
  never a failed check.
- The supplier gets our attempt ID and nothing about the customer or the person.
"""

from __future__ import annotations

import hmac
import json
import re
import time
from datetime import UTC, date, datetime
from hashlib import sha256

import httpx

from vv.providers.base import (
    AttemptHandle,
    EventRejected,
    Observation,
    ObservedCheck,
    ProviderEvent,
    ProviderUnavailable,
)

BASE_URL = "https://verification.didit.me"
PROVIDER_VERSION = "didit-v3-skeleton"
UNFINISHED = {"Not Started", "In Progress", "Awaiting User", "Resubmitted", "Abandoned", "Expired"}
FINISHED = {"Approved", "Declined", "In Review", "Kyc Expired"}
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_REFERENCE = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and _ISO_DATE.fullmatch(value) else None
    except ValueError:
        return None


def _latest(decision: dict, key: str) -> dict | None:
    items = decision.get(key) or []
    return items[-1] if items and isinstance(items[-1], dict) else None


def _simple(kind: str, item: dict | None, failed: str, unclear: str) -> ObservedCheck:
    if item is None:
        return ObservedCheck(kind, "not_run", ("evidence.missing",))
    status = item.get("status")
    if status == "Approved" and not item.get("warnings"):
        result, reasons = "pass", ()
    elif status == "Declined":
        result, reasons = "fail", (failed,)
    else:
        result, reasons = "inconclusive", (unclear,)
    score = item.get("score")
    return ObservedCheck(kind, result, reasons, float(score) if isinstance(score, int | float) else None,
                         "didit_0_100" if score is not None else None, item.get("method"))


def _document(item: dict | None, today: date) -> ObservedCheck:
    check = _simple("government_id", item, "document.authenticity_failed", "document.not_confirmed")
    if item is None:
        return check
    expires = _date(item.get("expiration_date"))
    if expires is not None and expires < today:
        others = {w.get("risk") for w in item.get("warnings") or [] if isinstance(w, dict)} - {"DOCUMENT_EXPIRED"}
        reasons = ("document.expired",) if not others else ("document.expired", "document.not_confirmed")
        return ObservedCheck("government_id", "fail", reasons)
    if check.result == "pass" and expires is None:  # some documents have no end date: a person looks at it
        return ObservedCheck("government_id", "inconclusive", ("document.expiry_not_known",))
    return check


class DiditAdapter:
    name = "didit"

    def __init__(self, *, api_key: str, webhook_secret: bytes, workflow_id: str, client: httpx.Client) -> None:
        # The client is passed in, so nothing in this class can open a connection by itself.
        self.secret, self.workflow_id, self.http = webhook_secret, workflow_id, client
        self.headers = {"x-api-key": api_key}

    def _call(self, method: str, path: str, *, body: dict | None = None, missing_ok: bool = False) -> dict | None:
        try:
            r = self.http.request(method, BASE_URL + path, json=body, headers=self.headers, timeout=10,
                                  follow_redirects=False)
            if missing_ok and r.status_code == 404:
                return None
            if not r.is_success:
                raise ProviderUnavailable(f"supplier answered {r.status_code}")
            out = r.json()
        except (httpx.HTTPError, ValueError):
            raise ProviderUnavailable("supplier could not be reached") from None
        if not isinstance(out, dict):
            raise ProviderUnavailable("unexpected answer")
        return out

    @staticmethod
    def _reference(value: str) -> str:
        if not _REFERENCE.fullmatch(value):
            raise ProviderUnavailable("unexpected reference")
        return value

    def create_attempt(self, *, session_id: str, attempt_id: str, idempotency_key: str,
                       correlation_id: str) -> AttemptHandle:
        # A repeated call with the same workflow and vendor_data returns the open session ("reused": true).
        out = self._call("POST", "/v3/session/", body={"workflow_id": self.workflow_id, "vendor_data": attempt_id})
        url = out.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ProviderUnavailable("unexpected answer")
        return AttemptHandle(self._reference(str(out.get("session_id"))), str(out.get("session_token", "")), url)

    def authenticate_event(self, raw_body: bytes, headers: dict[str, str]) -> ProviderEvent:
        """X-Signature: hex HMAC-SHA256 over the exact bytes. The signed body holds its own time and event ID."""
        given = {k.lower(): v for k, v in headers.items()}
        expected = hmac.new(self.secret, raw_body, sha256).hexdigest().encode()
        candidates = [given.get("x-signature", ""), given.get("x-signature-previous", "")]  # secret rotation
        if not any(hmac.compare_digest(expected, c.encode()) for c in candidates):
            raise EventRejected("bad signature")
        try:
            body = json.loads(raw_body)
            if abs(time.time() - int(body["timestamp"])) > 300:
                raise EventRejected("stale")
            return ProviderEvent(str(body["event_id"]), str(body["session_id"]))
        except (ValueError, KeyError, TypeError):
            raise EventRejected("malformed body") from None

    def fetch_result(self, provider_reference: str, *, correlation_id: str) -> Observation:
        ref = self._reference(provider_reference)
        d = self._call("GET", f"/v3/session/{ref}/decision/")
        status = d.get("status")
        if d.get("session_id") != ref or status not in UNFINISHED | FINISHED:
            raise ProviderUnavailable("unexpected answer")
        if status in UNFINISHED:  # an abandoned capture is not a failed check: our own deadline applies
            return Observation(f"obs_{ref}_pending", ref, "pending", PROVIDER_VERSION, ())
        document = _latest(d, "id_verifications")
        checks = (_document(document, datetime.now(UTC).date()),
                  _simple("face_match", _latest(d, "face_matches"), "face.no_match", "face.inconclusive"),
                  _simple("liveness", _latest(d, "liveness_checks"), "liveness.failed", "liveness.inconclusive"))
        if status != "Approved" and all(c.result == "pass" for c in checks):
            # The supplier has doubts that the single results do not show. Never approve over them.
            checks = (ObservedCheck("government_id", "inconclusive", ("document.not_confirmed",)), *checks[1:])
        return Observation(f"obs_{ref}", ref, "completed", PROVIDER_VERSION, checks,
                           document_date_of_birth=_date((document or {}).get("date_of_birth")))

    def request_deletion(self, provider_reference: str, *, correlation_id: str) -> str:
        ref = self._reference(provider_reference)
        session = self._call("GET", f"/v3/session/{ref}/decision/", missing_ok=True)
        if session is not None:
            # Deleting the session leaves a user profile with the name and date of birth. The profile goes first:
            # its key can only be read from the session, so a failure here can be repeated.
            if session.get("vendor_data"):
                self._call("POST", "/v3/users/delete/", body={"vendor_data_list": [session["vendor_data"]]},
                           missing_ok=True)
            self._call("DELETE", f"/v3/session/{ref}/delete/",
                       body={"deletion_instruction": "privacy_erasure", "instruction_id": correlation_id},
                       missing_ok=True)
        return f"didit:{ref}"

    def deletion_confirmed(self, provider_reference: str, *, correlation_id: str) -> bool:
        ref = self._reference(provider_reference)
        return self._call("GET", f"/v3/session/{ref}/decision/", missing_ok=True) is None
