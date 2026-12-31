"""Check by hand: the questions a reviewer answers, and what each answer is recorded as. Pure functions.

The check types differ from the machine ones on purpose (`same_face`, not `face_match`), so that nobody can take a
person's opinion for a measured result. There is no liveness: a photo cannot show that somebody was there.
"""

from __future__ import annotations

import secrets

from vv.domain.expectations import DATE_OF_BIRTH, MINIMUM_AGE

METHOD = "by_hand"
PROVIDER = "by_hand"
REVIEWER = "reviewer"  # checks.provider for an answer given by a person
ANSWERS = {"yes": "pass", "no": "fail", "cannot_tell": "inconclusive"}
QUESTIONS: dict[str, dict[str, str]] = {
    "document_looks_genuine": {"yes": "document.looks_genuine", "no": "document.looks_wrong",
                               "cannot_tell": "document.not_confirmed"},
    "document_not_expired": {"yes": "document.in_date", "no": "document.expired",
                             "cannot_tell": "document.expiry_not_known"},
    "same_face": {"yes": "face.looks_same", "no": "face.looks_different", "cannot_tell": "face.not_confirmed"},
    "photos_as_asked": {"yes": "photos.as_asked", "no": "photos.not_as_asked", "cannot_tell": "photos.not_confirmed"},
    DATE_OF_BIRTH: {"yes": "date_of_birth.matches", "no": "date_of_birth.mismatch",
                    "cannot_tell": "date_of_birth.not_known"},
    MINIMUM_AGE: {"yes": "age.minimum_reached", "no": "age.below_minimum", "cannot_tell": "age.not_known"},
}
MACHINE_ONLY = ("government_id", "face_match", "liveness")
ONLY_BY_HAND = ("document_looks_genuine", "document_not_expired", "same_face", "photos_as_asked")
_TWO_SIDES = {"driving_licence", "identity_card"}


def is_by_hand(definition: dict) -> bool:
    return definition.get("method") == METHOD


def photos_needed(document_type: str) -> list[str]:
    return ["document_front", "document_tilted", *(["document_back"] if document_type in _TWO_SIDES else []), "selfie"]


def new_prompts() -> dict[str, dict]:
    """What two of the photos must show. Random for every attempt, so that old photos do not fit."""
    tilt = secrets.choice(["tilt_left", "tilt_right", "tilt_top", "tilt_bottom"])
    face = secrets.choice([{"code": "paper_number", "value": 100 + secrets.randbelow(900)},
                           {"code": "fingers", "value": 1 + secrets.randbelow(4)}])
    return {"document_tilted": {"code": tilt}, "selfie": face}


def contradicts(answers: dict[str, str], expected_age: int | None, minimum_age: int | None) -> bool:
    """The date matches the expected one, but the age answer does not follow from that date."""
    if answers.get(DATE_OF_BIRTH) != "yes" or expected_age is None or minimum_age is None:
        return False
    return answers.get(MINIMUM_AGE) != ("yes" if expected_age >= minimum_age else "no")
