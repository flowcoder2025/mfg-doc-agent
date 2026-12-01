"""Canonical text for numbers and the canonical serialization (RULES.md 5.6, K33).

Expected texts are written by hand."""

import json
import sys
from collections.abc import Iterator
from fractions import Fraction

import pytest

from mda.canonical import (
    Json,
    canonical_bytes,
    decimal_fraction,
    decimal_text,
    digits_to_int,
    int_text,
    rational_json,
    sha256_json,
)


@pytest.fixture
def lowest_int_digit_limit() -> Iterator[None]:
    """Python's lowest settable limit on converting between integers and text."""
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.str_digits_check_threshold)  # 640
    try:
        yield
    finally:
        sys.set_int_max_str_digits(before)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Fraction(0), "0"),
        (Fraction(1200), "1200"),
        (Fraction(25, 2), "12.5"),
        (Fraction(1, 4), "0.25"),
        (Fraction(1, 1000), "0.001"),
        (Fraction(1201, 100), "12.01"),
        (Fraction(10**20), "100000000000000000000"),
        (Fraction(3, 8), "0.375"),
    ],
)
def test_k33_decimal_text(value: Fraction, text: str) -> None:
    assert decimal_text(value) == text
    assert decimal_fraction(text) == value


@pytest.mark.parametrize("value", [Fraction(1, 3), Fraction(5, 6), Fraction(-1)])
def test_decimal_text_refuses_what_has_no_decimal_text(value: Fraction) -> None:
    with pytest.raises(ValueError, match="decimal"):
        decimal_text(value)


@pytest.mark.parametrize("text", ["12.50", "012", ".5", "1.", "1e3", "-1", "1,200", " 1", ""])
def test_decimal_fraction_takes_only_decimal_text(text: str) -> None:
    with pytest.raises(ValueError, match="decimal text"):
        decimal_fraction(text)


def test_rational_json_is_lowest_terms() -> None:
    assert rational_json(Fraction(10000, 12)) == {"num": "2500", "den": "3"}
    assert rational_json(Fraction(1000)) == {"num": "1000", "den": "1"}


@pytest.mark.usefixtures("lowest_int_digit_limit")
def test_long_numbers_under_the_lowest_digit_limit() -> None:
    assert sys.get_int_max_str_digits() == 640
    digits = "7" * 2000
    value = digits_to_int(digits)
    assert int_text(value) == digits
    assert int_text(-value) == "-" + digits
    assert int_text(10**1500) == "1" + "0" * 1500
    long_decimal = "60." + "0" * 699 + "1"
    exact = Fraction(60 * 10**700 + 1, 10**700)
    assert decimal_fraction(long_decimal) == exact
    assert decimal_text(exact) == long_decimal
    assert rational_json(Fraction(1, 10**700)) == {"num": "1", "den": "1" + "0" * 700}
    assert len(sha256_json({"n": int_text(value)})) == 64


def test_keys_are_sorted_and_insertion_order_does_not_count() -> None:
    first: dict[str, Json] = {"b": "1", "a": {"d": None, "c": True}}
    second: dict[str, Json] = {"a": {"c": True, "d": None}, "b": "1"}
    assert canonical_bytes(first) == canonical_bytes(second)
    assert canonical_bytes(first) == b'{"a":{"c":true,"d":null},"b":"1"}'


def test_text_outside_ascii_is_escaped() -> None:
    assert canonical_bytes({"name": "예시"}) == b'{"name":"\\uc608\\uc2dc"}'
    assert canonical_bytes(["\ud800"]) == b'["\\ud800"]'  # a lone surrogate does not raise


def test_lists_keep_their_order() -> None:
    assert canonical_bytes(["b", "a"]) != canonical_bytes(["a", "b"])


@pytest.mark.parametrize("text", ["1", "1.5", '{"n": 2}', "[3]", '{"k": [true, 4]}'])
def test_numbers_must_be_written_as_text(text: str) -> None:
    with pytest.raises(TypeError, match="canonical JSON"):
        canonical_bytes(json.loads(text))  # a model dump could hold a number
