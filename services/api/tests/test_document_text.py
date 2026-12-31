"""Machine-readable lines and driver numbers. The examples are ICAO's own specimen and invented people."""

from __future__ import annotations

from datetime import date

import pytest

from vv.domain.document_text import Unreadable, _digit, driver_number, machine_lines

TODAY = date(2026, 12, 31)
ICAO_BIRTH = date(1974, 8, 12)
PASSPORT = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10"
CARD = "I<UTOD231458907<<<<<<<<<<<<<<<\n7408122F1204159UTO<<<<<<<<<<<6\nERIKSSON<<ANNA<MARIA<<<<<<<<<<"


def passport(surname="ERIKSSON", given="ANNA<MARIA", birth="900101", expiry="300101", number="AB1234567",
             personal="<" * 14) -> str:
    one = f"P<UTO{surname}<<{given}".ljust(44, "<")[:44]
    personal_digit = "<" if not personal.strip("<") else _digit(personal)
    two = f"{number}{_digit(number)}UTO{birth}{_digit(birth)}X{expiry}{_digit(expiry)}{personal}{personal_digit}"
    two += _digit(two[0:10] + two[13:20] + two[21:43])
    return f"{one}\n{two}"


def read(text, surname="Eriksson", given="Anna Maria", birth=date(1990, 1, 1), today=TODAY):
    return machine_lines(text, surname=surname, given_names=given, expected_birth=birth, today=today)


@pytest.mark.parametrize("text", [PASSPORT, CARD, PASSPORT.replace("\n", ""), CARD.lower(), PASSPORT + "\n\n",
                                  PASSPORT.replace("<<ANNA", " <<ANNA").replace(" <<", "<<")])
def test_the_official_specimens(text):
    out = read(text, birth=ICAO_BIRTH, today=date(2012, 4, 15))
    assert out == dict.fromkeys(("check_digits", "expiry_date", "date_of_birth", "surname", "given_names"), "agrees")
    assert read(text, birth=ICAO_BIRTH, today=date(2012, 4, 16))["expiry_date"] == "look_again"


def test_every_single_wrong_character_in_the_numbers_is_noticed():
    """Weights 7-3-1 catch every changed digit; letters 10 apart (A and K) are a known limit of the standard."""
    good = passport()
    start = good.index("\n") + 1
    fields = [i for i in range(44) if i not in (10, 11, 12, 20)]  # country and the field after the date have no digit
    for i in fields:
        for c in "0123456789":
            if good[start + i] != c and good[start + i].isdigit():
                bad = good[:start + i] + c + good[start + i + 1:]
                assert read(bad)["check_digits"] == "look_again", i


def test_a_personal_number_and_a_long_card_number():
    assert read(passport(personal="ZE184226B<<<<<"))["check_digits"] == "agrees"
    number = "D23145890734"
    first = f"I<UTO{number[:9]}<{number[9:]}{_digit(number)}".ljust(30, "<")
    second = f"900101{_digit('900101')}X300101{_digit('300101')}UTO".ljust(29, "<")
    second += _digit(first[5:30] + second[0:7] + second[8:15] + second[18:29])
    text = f"{first}\n{second}\nERIKSSON<<ANNA<MARIA<<<<<<<<<<"
    assert read(text)["check_digits"] == "agrees"
    assert read(text.replace("7734", "7735").replace("734", "735"))["check_digits"] == "look_again"


@pytest.mark.parametrize("printed,field,ok", [
    ("Müller", "MUELLER", True), ("Müller", "MULLER", True), ("Müller", "MILLER", False), ("O'Brien", "OBRIEN", True),
    ("O’Brien", "OBRIEN", True), ("Smith-Jones", "SMITH<JONES", True), ("van der Berg", "VAN<DER<BERG", True),
    ("Åse", "AASE", True), ("Åse", "ASE", True), ("Strauß", "STRAUSS", True), ("Łuczak", "LUCZAK", True),
    ("Sørensen", "SOERENSEN", True), ("Sørensen", "SORENSEN", True), ("García", "GARCIA", True),
    ("Smith", "SMYTH", False), ("Smith", "SMITHSON", False), ("Smithson", "SMITH", False)])
def test_printed_and_coded_names(printed, field, ok):
    assert read(passport(surname=field), surname=printed)["surname"] == ("agrees" if ok else "look_again")


def test_shortened_names_and_missing_input():
    long = "BARTHOLOMEW<ALEXANDER<CHRISTOPHER<MAXIMILIAN"
    assert read(passport(given=long), given=long.replace("<", " "))["given_names"] == "agrees"
    assert read(passport(given="ANNA"), given="Anna Maria")["given_names"] == "look_again"  # not a full line
    out = read(passport(), surname=" ", given="", birth=None)
    assert (out["surname"], out["given_names"], out["date_of_birth"]) == ("not_compared",) * 3


def test_dates():
    assert read(passport(), birth=date(1990, 1, 2))["date_of_birth"] == "look_again"
    assert read(passport(birth="9001<<"))["date_of_birth"] == "not_compared"  # a partly unknown date is allowed
    assert read(passport(expiry="261231"))["expiry_date"] == "agrees"
    assert read(passport(expiry="261230"))["expiry_date"] == "look_again"
    assert read(passport(expiry="301340"))["expiry_date"] == "look_again"


@pytest.mark.parametrize("text", ["", "P<UTO", PASSPORT[:-1], PASSPORT + "X", PASSPORT.replace("<", "-"), "é" * 88,
                                  "\n".join(["A" * 44] * 3)])
def test_unreadable_lines_never_repeat_what_was_typed(text):
    with pytest.raises(Unreadable) as e:
        read(text)
    assert str(e.value) == "Type 2 lines of 44 characters, or 3 lines of 30."


# ------------------------------------------------------------------ driver number (invented people)
def licence(text, surname="Morgan", given="Sarah Meredyth", birth=date(1976, 5, 11)):
    return driver_number(text, surname=surname, given_names=given, expected_birth=birth)


ALL = dict.fromkeys(("surname", "date_of_birth", "initials"), "agrees")


@pytest.mark.parametrize("text", ["MORGA705116SM9IJ", "MORGA755116SM9IJ", "morga 705116 sm9ij", "MORGA705116SM9IJ35"])
def test_driver_number_agrees_and_says_nothing_about_sex(text):
    assert licence(text) == ALL  # the same answer for both forms of the month


@pytest.mark.parametrize("text,changed", [
    ("SMITH705116SM9IJ", "surname"), ("MORGA805116SM9IJ", "date_of_birth"), ("MORGA706116SM9IJ", "date_of_birth"),
    ("MORGA705126SM9IJ", "date_of_birth"), ("MORGA705117SM9IJ", "date_of_birth"), ("MORGA705116SJ9IJ", "initials"),
    ("MORGA705116S99IJ", "initials")])
def test_driver_number_differences(text, changed):
    assert licence(text) == {**ALL, changed: "look_again"}


@pytest.mark.parametrize("surname,given,text", [
    ("Fox", "Al", "FOX99705116A99IJ"), ("MacDonald", "Ian James", "MCDON705116IJ9IJ"),
    ("MacDonald", "Ian James", "MACDO705116IJ9IJ"), ("McDonald", "Ian James", "MCDON705116IJ9IJ"),
    ("O'Neil", "Ian James Karl", "ONEIL705116IJ9IJ"), ("De La Cruz", "Ana", "DELAC705116A99IJ"),
    ("Müller", "Jörg", "MULLE705116J99IJ")])
def test_driver_number_surnames(surname, given, text):
    assert licence(text, surname, given) == ALL


def test_december_in_both_forms_and_northern_ireland():
    for month in ("12", "62"):
        assert licence(f"MORGA7{month}116SM9IJ", birth=date(1976, 12, 11)) == ALL
    assert set(licence("12345678").values()) == {"not_compared"}
    assert licence("MORGA735116SM9IJ") == dict.fromkeys(ALL, "look_again")  # no such month


@pytest.mark.parametrize("text", ["", "MORGA", "MORGA705116SM9I", "MORGA705116SM9IJ3", "MORGA705116SM9I!"])
def test_unreadable_driver_number(text):
    with pytest.raises(Unreadable) as e:
        licence(text)
    assert str(e.value) == "Type the 16 characters of field 5."


def test_an_old_passport_and_an_empty_number_are_looked_at_again():
    assert read(passport(expiry="990101"))["expiry_date"] == "look_again"  # 1999, not 2099
    assert read(passport(number="<<<<<<<<<"))["check_digits"] == "look_again"
