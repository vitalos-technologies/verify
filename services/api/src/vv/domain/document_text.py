"""Help for a reviewer: do the letters and numbers on a document agree with each other? Pure functions.

- The machine-readable lines of a passport (ICAO 9303, 2 x 44) or an identity card (3 x 30).
- The 16-character driver number of a licence from Great Britain.

A finding is only "agrees", "look_again" or "not_compared". It never decides anything, and agreement proves nothing:
anyone can calculate a check digit. Nothing typed here is stored, logged or returned. Both the lines and the driver
number also show the holder's sex; it is never read out, not even as a finding.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta

AGREES, LOOK_AGAIN, NOT_COMPARED = "agrees", "look_again", "not_compared"
Findings = dict[str, str]
LONGEST_VALIDITY = timedelta(days=15 * 366)  # the year has two digits: 99 means 1999, not 2099


class Unreadable(ValueError):
    """The typed text does not have the right length or characters. The message never repeats it."""


def _finding(ok: bool | None) -> str:
    return NOT_COMPARED if ok is None else AGREES if ok else LOOK_AGAIN


# ------------------------------------------------------------------ names
# ICAO 9303-3 allows two spellings for some letters; both are accepted.
_LONG = {"Ä": "AE", "Ö": "OE", "Ü": "UE", "Å": "AA", "Æ": "AE", "Ø": "OE", "Œ": "OE", "ß": "SS", "ẞ": "SS", "Þ": "TH",
         "Ð": "D", "Ł": "L", "Đ": "D", "Ñ": "N", "Ĳ": "IJ"}


def _spellings(name: str) -> set[str]:
    """How a printed name can appear in capital letters A to Z, with single spaces between the parts."""
    upper = unicodedata.normalize("NFC", name.strip()).replace("ß", "ẞ").upper()

    def plain(text: str) -> str:
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
        text = re.sub(r"['’`.]", "", text)
        return " ".join(re.sub(r"[^A-Z]+", " ", text).split())
    kept = {"Æ": "AE", "Ø": "O", "Œ": "OE", "ẞ": "SS", "Þ": "TH", "Ð": "D", "Ł": "L", "Đ": "D", "Ĳ": "IJ"}
    return {plain("".join(table.get(c, c) for c in upper)) for table in (_LONG, kept)} - {""}


def _same_name(printed: str, field: str, *, cut_off: bool) -> bool | None:
    options = _spellings(printed)
    if not options:
        return None
    return field in options or (cut_off and bool(field) and any(o.startswith(field) for o in options))


# ------------------------------------------------------------------ machine-readable lines
def _digit(text: str) -> str:
    values = [0 if c == "<" else int(c) if c.isdigit() else ord(c) - 55 for c in text]
    return str(sum(v * (7, 3, 1)[i % 3] for i, v in enumerate(values)) % 10)


def _check(text: str, digit: str, *, may_be_empty: bool = False) -> bool:
    if may_be_empty and digit == "<" and not text.strip("<"):
        return True
    return _digit(text) == digit


def _short_date(value: date) -> str:
    return value.strftime("%y%m%d")


def _lines(text: str) -> list[str]:
    lines = [re.sub(r"\s", "", line).upper().replace("«", "<<") for line in text.splitlines()]
    lines = [line for line in lines if line]
    if len(lines) == 1:  # typed or pasted without a line break
        size = {88: 44, 90: 30}.get(len(lines[0]), 0)
        lines = [lines[0][i:i + size] for i in range(0, len(lines[0]), size)] if size else lines
    sizes = [len(x) for x in lines]
    if sizes not in ([44, 44], [30, 30, 30]) or not all(re.fullmatch(r"[A-Z0-9<]+", x) for x in lines):
        raise Unreadable("Type 2 lines of 44 characters, or 3 lines of 30.")
    return lines


def machine_lines(text: str, *, surname: str, given_names: str, expected_birth: date | None, today: date) -> Findings:
    lines = _lines(text)
    if len(lines) == 2:
        names, second = lines[0][5:], lines[1]
        number, number_digit = second[0:9], second[9]
        birth, birth_digit, expiry, expiry_digit = second[13:19], second[19], second[21:27], second[27]
        rest_ok = _check(second[28:42], second[42], may_be_empty=True)
        whole = second[0:10] + second[13:20] + second[21:43]
        whole_digit = second[43]
        kind_ok = lines[0][0] == "P"
    else:
        first, second, names = lines
        number, number_digit = first[5:14], first[14]
        if number_digit == "<":  # a long number continues in the next field, followed by its check digit
            tail = first[15:30].split("<", 1)[0]
            number, number_digit = number + tail[:-1], tail[-1:] or "x"
        birth, birth_digit, expiry, expiry_digit = second[0:6], second[6], second[8:14], second[14]
        rest_ok = True
        whole = first[5:30] + second[0:7] + second[8:15] + second[18:29]
        whole_digit = second[29]
        kind_ok = first[0] in "ACI"
    digits_ok = all((kind_ok, bool(number.strip("<")),
                     _check(number, number_digit), _check(birth, birth_digit), _check(expiry, expiry_digit),
                     rest_ok, _check(whole, whole_digit)))
    surname_field, _, given_field = names.partition("<<")
    cut_off = not names.endswith("<")  # a full line can mean a shortened name
    given_field = " ".join(given_field.replace("<", " ").split())
    surname_field = " ".join(surname_field.replace("<", " ").split())
    try:
        expires = date(2000 + int(expiry[:2]), int(expiry[2:4]), int(expiry[4:6]))
        expiry_ok: bool | None = today <= expires <= today + LONGEST_VALIDITY
    except ValueError:
        expiry_ok = False
    birth_ok = None if expected_birth is None or not birth.isdigit() else birth == _short_date(expected_birth)
    return {"check_digits": _finding(digits_ok), "expiry_date": _finding(expiry_ok),
            "date_of_birth": _finding(birth_ok),
            "surname": _finding(_same_name(surname, surname_field, cut_off=cut_off and not given_field)),
            "given_names": _finding(_same_name(given_names, given_field, cut_off=cut_off))}


# ------------------------------------------------------------------ driver number, Great Britain
_DRIVER = re.compile(r"([A-Z]{1,5}9{0,4})(\d)([0156]\d)(\d\d)(\d)([A-Z9]{2})[A-Z0-9][A-Z]{2}")


def driver_number(text: str, *, surname: str, given_names: str, expected_birth: date | None) -> Findings:
    """The layout is not published by DVLA as a rule; it is widely described. So a difference means: look again."""
    compact = re.sub(r"\s", "", text).upper()
    if re.fullmatch(r"\d{8}", compact):  # Northern Ireland: the number carries no name or date
        return {"surname": NOT_COMPARED, "date_of_birth": NOT_COMPARED, "initials": NOT_COMPARED}
    if len(compact) == 18 and compact[16:].isdigit():  # the issue number printed after it
        compact = compact[:16]
    if len(compact) != 16 or not re.fullmatch(r"[A-Z0-9]+", compact):
        raise Unreadable("Type the 16 characters of field 5.")
    m = _DRIVER.fullmatch(compact)
    if m is None or len(m.group(1)) != 5:
        return {"surname": LOOK_AGAIN, "date_of_birth": LOOK_AGAIN, "initials": LOOK_AGAIN}
    name, decade, month, day, year, initials = m.groups()
    wanted = {re.sub("^MAC", "MC", s.replace(" ", "")) for s in _spellings(surname)}
    wanted |= {s.replace(" ", "") for s in _spellings(surname)}
    surname_ok = any(w[:5].ljust(5, "9") == name for w in wanted) if wanted else None
    birth_ok = None
    if expected_birth is not None:
        # The first digit of the month also carries the holder's sex. It is reduced here and goes nowhere else.
        plain_month = f"{int(month[0]) % 5}{month[1]}"
        birth_ok = (decade + year, plain_month, day) == (f"{expected_birth:%y}", f"{expected_birth:%m}",
                                                         f"{expected_birth:%d}")
    firsts = {"".join(p[0] for p in s.split())[:2].ljust(2, "9") for s in _spellings(given_names)}
    return {"surname": _finding(surname_ok), "date_of_birth": _finding(birth_ok),
            "initials": _finding(initials in firsts if firsts else None)}
