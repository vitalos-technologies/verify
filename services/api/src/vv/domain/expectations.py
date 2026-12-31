"""Compare a document's date of birth with what the customer expects. Pure functions; dates are never stored or logged.

Two separate answers, each yes (pass), no (fail) or not known (inconclusive / not_run):
- date_of_birth_match: is it the date the customer expects?
- minimum_age: is the person at least that old today, according to the document?

This is arithmetic on a date read from an accepted identity document. It is not age estimation or age
assurance (M11), and it never accepts a threshold below 18 (IMP-22).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

DATE_OF_BIRTH = "date_of_birth_match"
MINIMUM_AGE = "minimum_age"
COMPARED = (DATE_OF_BIRTH, MINIMUM_AGE)
ADULT_AGE = 18
OLDEST_YEARS = 120
COMPARE_VERSION = "compare-1"


@dataclass(frozen=True)
class Compared:
    type: str
    result: str
    reasons: tuple[str, ...]


def age_on(born: date, today: date) -> int:
    """Completed years. Someone born on 29 February reaches a new age on 1 March in other years."""
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def plausible(born: date, today: date) -> bool:
    return born <= today and age_on(born, today) <= OLDEST_YEARS


def document_date_usable(result: str, reasons: tuple[str, ...]) -> bool:
    """A date counts only from a document that passed, or whose only fault is that it has expired."""
    return result == "pass" or (result == "fail" and tuple(reasons) == ("document.expired",))


def compare(wanted: list[str], *, government_id: tuple[str, tuple[str, ...]] | None, on_document: date | None,
            expected: date | None, minimum_age: int | None, today: date) -> list[Compared]:
    reached = government_id is not None and government_id[0] not in ("error", "not_run")
    usable = reached and document_date_usable(*government_id)
    born = on_document if usable and on_document is not None and plausible(on_document, today) else None
    unknown = "inconclusive" if reached else "not_run"
    out = []
    if DATE_OF_BIRTH in wanted:
        if born is None or expected is None:
            out.append(Compared(DATE_OF_BIRTH, unknown, ("date_of_birth.not_known",)))
        elif born == expected:
            out.append(Compared(DATE_OF_BIRTH, "pass", ("date_of_birth.matches",)))
        else:
            out.append(Compared(DATE_OF_BIRTH, "fail", ("date_of_birth.mismatch",)))
    if MINIMUM_AGE in wanted:
        if born is None or minimum_age is None:
            out.append(Compared(MINIMUM_AGE, unknown, ("age.not_known",)))
        elif age_on(born, today) >= minimum_age:
            out.append(Compared(MINIMUM_AGE, "pass", ("age.minimum_reached",)))
        else:
            out.append(Compared(MINIMUM_AGE, "fail", ("age.below_minimum",)))
    return out

