import pytest

from prompts.formatting import (
    digits,
    phone_digits,
    speak_cpt_codes,
    speak_date,
    speak_places,
    spell,
    spoken_code,
    us_date,
)


@pytest.mark.parametrize(
    ("raw", "shown"), [("1990-01-23", "01/23/1990"), ("2000-09-16", "09/16/2000")]
)
def test_an_iso_date_is_shown_month_first(raw: str, shown: str) -> None:
    assert us_date(raw) == shown


@pytest.mark.parametrize("raw", ["01/23/1990", "Jan 23 1990", "1990-02-30", ""])
def test_anything_else_is_shown_as_sent(raw: str) -> None:
    assert us_date(raw) == raw


@pytest.mark.parametrize(
    ("raw", "spoken"),
    [("2000-02-29", "February 29, 2000"), ("2019-03-04", "March 4, 2019")],
)
def test_an_iso_date_is_spoken_with_its_month_named(raw: str, spoken: str) -> None:
    assert speak_date(raw) == spoken


@pytest.mark.parametrize("raw", ["03/04/2019", "1990-02-30", ""])
def test_a_date_that_is_not_iso_is_spoken_as_sent(raw: str) -> None:
    assert speak_date(raw) == raw


def test_and_marks_a_trailing_code_only_never_a_trailing_range() -> None:
    assert speak_cpt_codes(["840", "97151", "97152", "97153"]) == "840, 97151 to 97153"
    assert (
        speak_cpt_codes(["97151", "97152", "97153", "840"]) == "97151 to 97153, and 840"
    )


def test_an_outpatient_hospital_is_named_in_words() -> None:
    assert (
        speak_places(["on_campus_outpatient_hospital"])
        == "on-campus outpatient hospital"
    )


def test_places_are_read_in_the_fixed_order() -> None:
    assert (
        speak_places(["on_campus_outpatient_hospital", "home", "office"])
        == "office, home, and on-campus outpatient hospital"
    )


@pytest.mark.parametrize("raw", ["+12025550123", "(202) 555-0123", "2025550123"])
def test_a_phone_number_is_given_as_its_ten_digits(raw: str) -> None:
    assert phone_digits(raw) == "2025550123"


@pytest.mark.parametrize("raw", ["12-3456789", "123456789", " 123 456 789 "])
def test_a_tax_id_is_given_as_its_digits(raw: str) -> None:
    assert digits(raw) == "123456789"


@pytest.mark.parametrize(
    ("raw", "spelled"),
    [
        ("Kim", "K, I, M"),
        ("Mary Ann", "M, A, R, Y, A, N, N"),
        ("Jo-Ann ", "J, O, A, N, N"),
    ],
)
def test_a_name_is_spelled_by_its_letters_only(raw: str, spelled: str) -> None:
    assert spell(raw) == spelled


@pytest.mark.parametrize(
    ("raw", "spoken"),
    [
        ("ab73921", "AB73921"),
        ("AB-73921", "AB73921"),
        ("AB12.3", "AB123"),
        ("AB  73921", "AB 73921"),
        ("-", "-"),
    ],
)
def test_a_reference_is_read_back_as_capitals_and_digits(raw: str, spoken: str) -> None:
    assert spoken_code(raw) == spoken
