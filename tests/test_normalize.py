"""Value normalization (RULES.md 5.4, K4, K5, K21, K24, K34): T-NORM 1 to 8.

Every expected value below is derived by hand from RULES.md (and, where RULES.md is
silent, from the choice written in the ``mda/normalize.py`` docstring), not taken from the
implementation's output.
"""

import sys
import unicodedata
from collections.abc import Iterator
from datetime import date
from fractions import Fraction
from typing import Literal

import pytest
from mdcontract.enums import DocType, FieldStatus
from mdcontract.extraction import BIZ_NO_FIELDS, DATE_FIELDS, HEADER_FIELDS, LINE_FIELDS, Field
from mdcontract.extraction import NUMBER_FIELDS as CONTRACT_NUMBER_FIELDS

from mda.normalize import (
    FIELD_KINDS,
    WHITE_SPACE,
    CodeValue,
    EditPathError,
    FieldEdit,
    FieldKind,
    Source,
    UnitValue,
    Verdict,
    code_key,
    is_blank,
    normalize,
    normalize_biz_no,
    parse_date,
    parse_number,
)
from tests.extraction_builders import (
    UNIT_ALIASES,
    absent,
    extraction,
    header,
    line,
    line_from,
    read,
    read_ev,
    unreadable,
)

# --- the field table -----------------------------------------------------------------------


def test_field_kinds_cover_exactly_the_contract_fields() -> None:
    assert set(FIELD_KINDS) == set(HEADER_FIELDS) | set(LINE_FIELDS)
    assert not set(HEADER_FIELDS) & set(LINE_FIELDS)


def _of_kind(kind: FieldKind) -> set[str]:
    return {name for name, k in FIELD_KINDS.items() if k is kind}


def test_field_kinds_match_the_contract_and_5_4() -> None:
    assert _of_kind(FieldKind.NUMBER) == set(CONTRACT_NUMBER_FIELDS)
    assert _of_kind(FieldKind.DATE) == set(DATE_FIELDS)
    assert _of_kind(FieldKind.BIZ_NO) == set(BIZ_NO_FIELDS)
    assert _of_kind(FieldKind.UNIT) == {"unit"}
    assert _of_kind(FieldKind.ITEM_CODE) == {"item_code"}
    assert _of_kind(FieldKind.PO_NUMBER) == {"po_number"}
    assert _of_kind(FieldKind.DOC_NUMBER) == {"doc_number"}
    assert _of_kind(FieldKind.TEXT) == {
        "supplier_name",
        "buyer_name",
        "delivery_place",
        "item_name",
        "spec",
        "note",
    }


# --- T-NORM 1 and 2: numbers (5.4, K21) ----------------------------------------------------

ACCEPTED_NUMBERS = [
    # T-NORM 1
    ("1,200", Fraction(1200)),
    ("₩1,200", Fraction(1200)),
    ("₩ 1,200", Fraction(1200)),
    ("1,200원", Fraction(1200)),
    ("\uff11\uff0c\uff12\uff10\uff10", Fraction(1200)),  # full-width digits and comma
    ("12.5", Fraction(25, 2)),
    (" 1,200 ", Fraction(1200)),
    # plain and decimal
    ("1200", Fraction(1200)),
    ("0", Fraction(0)),
    ("12.50", Fraction(25, 2)),  # compared as a number: 12.50 = 12.5
    ("0.5", Fraction(1, 2)),
    ("1,200.5", Fraction(2401, 2)),
    ("1,234,567", Fraction(1234567)),
    ("0.1", Fraction(1, 10)),
    # leading zeros are accepted (K21)
    ("007", Fraction(7)),
    ("00.5", Fraction(1, 2)),
    ("0,001", Fraction(1)),
    ("001,000", Fraction(1000)),
    # currency marks (5.4): one leading ₩ or backslash, one trailing 원, with their spaces
    ("\\1,200", Fraction(1200)),
    ("\\ 1200", Fraction(1200)),
    ("₩1,200원", Fraction(1200)),
    ("₩ 1,200 원", Fraction(1200)),
    ("1200 원", Fraction(1200)),
    ("1200원", Fraction(1200)),
    ("\uffe61,200", Fraction(1200)),  # full-width won sign, NFKC gives the won sign
    ("\uff3c1,200", Fraction(1200)),  # full-width backslash, NFKC gives a backslash
    # whitespace around (NFKC turns the ideographic and no-break spaces into spaces)
    ("\t1200\n", Fraction(1200)),
    ("\u30001200\u3000", Fraction(1200)),
    ("\u00a01200", Fraction(1200)),
    ("₩\u30001,200", Fraction(1200)),
    ("₩  1,200", Fraction(1200)),  # a run of whitespace after the mark
    ("1,200  원", Fraction(1200)),
    ("\\\t1200", Fraction(1200)),
    # look-alikes that NFKC turns into ASCII (5.4 applies NFKC first)
    ("\uff11\uff0e\uff15", Fraction(3, 2)),  # full-width full stop
    ("1\ufe50200", Fraction(1200)),  # small comma
    ("\u2460200", Fraction(1200)),  # circled digit one
    ("1\u00b200", Fraction(1200)),  # superscript two
    ("\U0001d7cf\U0001d7d0\U0001d7ce\U0001d7ce", Fraction(1200)),  # mathematical bold digits
    # one character that NFKC expands to several
    ("\u325100", Fraction(2100)),  # circled number twenty one
    ("\U0001f102000", Fraction(1000)),  # digit one comma
    ("\u24885", Fraction(3, 2)),  # digit one full stop
    # 15 digits before the point is the limit (commas not counted)
    ("999999999999999", Fraction(999999999999999)),
    ("999,999,999,999,999", Fraction(999999999999999)),
    ("123456789012345.678", Fraction(123456789012345678, 1000)),
    ("000000000000001", Fraction(1)),  # 15 digits counting the leading zeros
    # K42: every White_Space character is a space, also those NFKC keeps
    ("\x851200", Fraction(1200)),  # next line
    ("\u16801200\u1680", Fraction(1200)),  # ogham space mark
    ("\u20281200\u2029", Fraction(1200)),  # line and paragraph separators
    ("\u2003\u20051200", Fraction(1200)),  # em and four-per-em spaces
    ("\u205f1200", Fraction(1200)),
    ("₩\u16801,200\u2028원", Fraction(1200)),
    ("\x0b\x0c1200\r\n", Fraction(1200)),
]


@pytest.mark.parametrize(("text", "value"), ACCEPTED_NUMBERS)
def test_t_norm_1_number_accepted(text: str, value: Fraction) -> None:
    assert parse_number(text) == value


REJECTED_NUMBERS = [
    # T-NORM 2
    "1.200.000",
    "1,20",
    "1 200",
    "(1,200)",
    "-5",
    "1e3",
    "60 EA",
    "",
    "1O0",  # letter O
    "1234567890123456",  # 16 digits
    # K21
    ".5",
    "1.",
    "+1",
    # commas only in groups of three before the point
    "1,2000",
    "1,2345",
    "12,00",
    "1,234,56",
    ",200",
    "1,,200",
    "1,200,",
    "1200,",
    "1.000,5",
    "1,200.5,0",
    "1234,567",
    # several points
    "1..5",
    "1.2.3",
    # more than 15 digits before the point
    "1,234,567,890,123,456",
    "0000000000000001",  # leading zeros count
    # signs and other notations
    "1E3",
    "\u22125",  # minus sign
    "\uff0d5",  # full-width hyphen-minus (NFKC gives "-5")
    "₩-1,200",
    "1_000",
    "0x10",
    "\u00bd",  # one half; NFKC gives 1, fraction slash, 2
    "\u2474",  # parenthesized digit one; NFKC gives (1)
    "\u33e0",  # telegraph symbol for day one; NFKC gives 1 and a CJK character
    # digits of other scripts stay what they are under NFKC
    "\u0661\u0662\u0663",  # Arabic-Indic
    "\u06f1\u06f2\u06f3",  # extended Arabic-Indic
    "\u0967\u0968\u0969",  # Devanagari
    # letters that look like digits
    "l00",
    "1OO",
    "I200",
    # separators that NFKC does not turn into comma or point
    "1\u3001200",  # ideographic comma
    "1\u30025",  # ideographic full stop
    "1\u00b7200",  # middle dot
    "1'200",
    "1\u200b200",  # zero-width space
    # currency marks in the wrong place or twice, or other currencies
    "₩₩1200",
    "₩\\1200",
    "1200₩",
    "원1200",
    "1200원원",
    "₩",
    "원",
    "₩ 원",
    "1,200원정",
    "\u00a51200",  # yen sign
    "$1200",
    "1200 KRW",
    "60EA",
    "   ",
    # K42: U+001C to U+001F are not spaces (str.isspace says they are)
    "\x1c1200",
    "1200\x1f",
    "\x1d1200\x1e",
    "₩\x1c1200",
    "1200\x1e원",
]


@pytest.mark.parametrize("text", REJECTED_NUMBERS)
def test_t_norm_2_number_rejected(text: str) -> None:
    assert parse_number(text) is None


def test_k42_white_space_is_the_unicode_property() -> None:
    # PropList.txt White_Space: 0009..000D, 0020, 0085, 00A0, 1680, 2000..200A, 2028, 2029,
    # 202F, 205F, 3000. That is str.isspace's set without U+001C to U+001F.
    expected = (
        {chr(c) for c in range(0x09, 0x0E)}
        | {" ", "\x85", "\xa0", "\u1680", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000"}
        | {chr(c) for c in range(0x2000, 0x200B)}
    )
    assert set(WHITE_SPACE) == expected
    assert len(WHITE_SPACE) == 25
    assert expected == {chr(c) for c in range(0x110000) if chr(c).isspace()} - {
        "\x1c",
        "\x1d",
        "\x1e",
        "\x1f",
    }


# --- 1. a decimal part longer than Python's int() conversion limit ---------------------------

LONG = 5000  # more than 4,300 digits
ONE_AND_A_HALF_THEN_ZEROS = "1.5" + "0" * LONG  # ends in 0: 3/2
ONE_THEN_TINY = "1." + "0" * LONG + "1"  # ends in 1: 1 + 10 ** -(LONG + 1)
TINY_VALUE = Fraction(10 ** (LONG + 1) + 1, 10 ** (LONG + 1))
ONES = "0." + "1" * (2 * LONG)  # 10,000 ones after the point
ONES_VALUE = Fraction((10 ** (2 * LONG) - 1) // 9, 10 ** (2 * LONG))


def test_long_decimal_part_is_a_number() -> None:
    assert parse_number(ONE_AND_A_HALF_THEN_ZEROS) == Fraction(3, 2)
    assert parse_number(ONE_THEN_TINY) == TINY_VALUE
    assert parse_number(ONES) == ONES_VALUE
    assert parse_number("₩ 1,200." + "0" * LONG + " 원") == Fraction(1200)


def test_long_texts_do_not_raise_anywhere() -> None:
    long_digits = "1" * (2 * LONG)
    assert parse_number(long_digits) is None  # more than 15 digits before the point
    assert parse_number(long_digits + "." + long_digits) is None
    assert parse_date(long_digits) is None
    assert parse_date("2026-11-17" + long_digits) is None
    assert normalize_biz_no(long_digits) is None
    assert normalize_biz_no("-" * LONG + "2148612345") == "2148612345"


@pytest.mark.parametrize(
    ("value", "evidence", "verdict", "number"),
    [
        (ONE_AND_A_HALF_THEN_ZEROS, ONE_AND_A_HALF_THEN_ZEROS, Verdict.READ, Fraction(3, 2)),
        (ONE_THEN_TINY, ONE_THEN_TINY, Verdict.READ, TINY_VALUE),
        (ONE_AND_A_HALF_THEN_ZEROS, "1.5", Verdict.READ, Fraction(3, 2)),  # equal as numbers
        ("1.5", ONE_AND_A_HALF_THEN_ZEROS, Verdict.READ, Fraction(3, 2)),
        (ONE_THEN_TINY, "1", Verdict.EVIDENCE_MISMATCH, None),  # value long, evidence differs
        ("1", ONE_THEN_TINY, Verdict.EVIDENCE_MISMATCH, None),  # evidence long and differs
        (ONES, ONES, Verdict.READ, ONES_VALUE),
    ],
    ids=["zeros", "tiny", "zeros-vs-short", "short-vs-zeros", "tiny-vs-1", "1-vs-tiny", "ones"],
)
def test_long_decimal_part_in_value_and_evidence(
    value: str, evidence: str, verdict: Verdict, number: Fraction | None
) -> None:
    doc = normalize(extraction(lines=[line(qty=read_ev(value, evidence))]), [], UNIT_ALIASES)
    qty = doc.line("p1-1").qty
    assert qty.verdict is verdict
    assert qty.as_number() == number


@pytest.mark.parametrize(
    ("edit", "number"),
    [(ONE_AND_A_HALF_THEN_ZEROS, Fraction(3, 2)), (ONE_THEN_TINY, TINY_VALUE)],
    ids=["zeros", "tiny"],
)
def test_long_decimal_part_in_an_edit(edit: str, number: Fraction) -> None:
    doc = normalize(extraction(), [FieldEdit("line:p1-1.unit_price", edit)], UNIT_ALIASES)
    price = doc.line("p1-1").unit_price
    assert price.source is Source.HUMAN
    assert price.verdict is Verdict.READ
    assert price.as_number() == number


@pytest.fixture
def lowest_int_digit_limit() -> Iterator[None]:
    """Python's lowest settable limit on converting a string to an integer, for one test."""
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.str_digits_check_threshold)  # 640
    try:
        yield
    finally:
        sys.set_int_max_str_digits(before)


@pytest.mark.usefixtures("lowest_int_digit_limit")
def test_long_decimal_part_under_the_lowest_digit_limit() -> None:
    assert sys.get_int_max_str_digits() == 640
    exact_640 = "0." + "7" * 640
    exact_641 = "0." + "7" * 641
    assert parse_number(exact_640) == Fraction(7 * (10**640 - 1) // 9, 10**640)
    assert parse_number(exact_641) == Fraction(7 * (10**641 - 1) // 9, 10**641)
    assert parse_number(ONE_THEN_TINY) == TINY_VALUE
    assert parse_number(ONES) == ONES_VALUE
    cases = [
        (ONES, ONES, Verdict.READ, ONES_VALUE),  # value and evidence the same
        (ONES, "0", Verdict.EVIDENCE_MISMATCH, None),  # evidence differs
        ("0", ONES, Verdict.EVIDENCE_MISMATCH, None),  # long evidence differs
        (ONE_THEN_TINY, ONE_THEN_TINY, Verdict.READ, TINY_VALUE),
    ]
    for value, evidence, verdict, number in cases:
        doc = normalize(extraction(lines=[line(qty=read_ev(value, evidence))]), [], UNIT_ALIASES)
        assert doc.line("p1-1").qty.verdict is verdict
        assert doc.line("p1-1").qty.as_number() == number
    edited = normalize(extraction(), [FieldEdit("line:p1-1.qty", ONES)], UNIT_ALIASES)
    assert edited.line("p1-1").qty.verdict is Verdict.READ
    assert edited.line("p1-1").qty.as_number() == ONES_VALUE


# --- T-NORM 3: dates (5.4) -----------------------------------------------------------------

ACCEPTED_DATES = [
    # the six forms
    ("2026-11-17", date(2026, 11, 17)),
    ("2026.11.17", date(2026, 11, 17)),
    ("2026/11/17", date(2026, 11, 17)),
    ("2026. 11. 17.", date(2026, 11, 17)),
    ("2026년 11월 17일", date(2026, 11, 17)),
    ("26.11.17", date(2026, 11, 17)),
    # YYYY. M. D.: the spaces after the dots and the final dot are optional
    ("2026. 11. 17", date(2026, 11, 17)),
    ("2026.11.17.", date(2026, 11, 17)),
    ("2026.11. 17.", date(2026, 11, 17)),
    ("2026. 1. 5.", date(2026, 1, 5)),
    ("2026.1.5", date(2026, 1, 5)),
    ("2026. 01. 05.", date(2026, 1, 5)),
    ("2026년 1월 5일", date(2026, 1, 5)),
    # YY.MM.DD is 20YY
    ("00.01.01", date(2000, 1, 1)),
    ("99.12.31", date(2099, 12, 31)),
    # a leap day that exists
    ("2024-02-29", date(2024, 2, 29)),
    # K41: NFKC and the surrounding spaces (K42) first, as for numbers
    (" 2026-11-17", date(2026, 11, 17)),
    ("2026-11-17 ", date(2026, 11, 17)),
    ("\t\u30002026-11-17\u00a0\n", date(2026, 11, 17)),
    ("\uff12\uff10\uff12\uff16-\uff11\uff11-\uff11\uff17", date(2026, 11, 17)),  # full-width
    ("2026\uff0e11\uff0e17", date(2026, 11, 17)),  # full-width full stops
    ("2026\uff0f11\uff0f17", date(2026, 11, 17)),  # full-width solidus
    ("2026\uff0d11\uff0d17", date(2026, 11, 17)),  # full-width hyphen-minus
    ("\uff12\uff16.\uff11\uff11.\uff11\uff17", date(2026, 11, 17)),
    ("\uff12\uff10\uff12\uff16년 \uff11\uff11월 \uff11\uff17일", date(2026, 11, 17)),
    # K41, K42: the one space inside a form is any one White_Space character
    ("2026.\u300011.\u300017.", date(2026, 11, 17)),  # NFKC gives a space
    ("2026.\t11.\t17.", date(2026, 11, 17)),
    ("2026년\u300011월\u300017일", date(2026, 11, 17)),
    ("2026년\u202811월\u202817일", date(2026, 11, 17)),  # line separator
]


@pytest.mark.parametrize(("text", "value"), ACCEPTED_DATES)
def test_t_norm_3_date_accepted(text: str, value: date) -> None:
    assert parse_date(text) == value


REJECTED_DATES = [
    # T-NORM 3
    "2026-13-01",
    "2026-02-30",
    "11/17",
    # days and months that do not exist
    "2025-02-29",
    "2026-11-31",
    "2026-00-10",
    "2026-11-00",
    "0000-01-01",
    "2026. 11. 31.",
    # two digits are required for month and day in the -, /, YYYY.MM.DD and YY forms
    "2026-1-5",
    "2026/1/5",
    "26.1.5",
    # YY only with dots, and without spaces or a final dot
    "26-11-17",
    "26/11/17",
    "26. 11. 17.",
    "26.11.17.",
    # spacing outside what each form allows
    "2026.  11. 17.",
    "2026. 11.  17.",  # two spaces after the second dot
    "2026 .11.17",
    "2026년11월17일",  # K41: one space after 년 and after 월
    "2026년11월 17일",  # none after 년 only
    "2026년 11월17일",  # none after 월 only
    "2026년  11월 17일",  # two after 년
    "2026년 11월  17일",  # two after 월
    "2026년\u3000\u300011월 17일",  # two, NFKC'd to spaces
    "2026년 11월 17 일",
    "2026 년 11월 17일",
    "2026 - 11 - 17",  # K41: no spaces in the other four forms
    "2026- 11-17",
    "2026 /11/17",
    "26. 11.17",
    "2026. \t11. 17.",  # two spaces after a dot
    # K42: U+001C to U+001F are not spaces
    "\x1c2026-11-17",
    "2026-11-17\x1f",
    "2026.\x1d11.\x1d17.",
    "2026년\x1e11월 17일",
    # incomplete or extra
    "2026년 11월 17",
    "2026년 11월 17일.",
    "2026.11.17..",
    "2026/11/17/",
    "2026-11-17T00:00",
    "20261117",
    "17/11/2026",
    "",
    # digits that NFKC leaves alone, and separators it does not turn into ASCII
    "\u0662\u0660\u0662\u0666-\u0661\u0661-\u0661\u0667",  # Arabic-Indic digits
    "2026\u201011\u201017",  # hyphen U+2010
    "2026\u301011\u301017",  # a bracket, not a separator
    "2026\u00b711\u00b717",  # middle dot
    "2O26-11-17",  # letter O
]


@pytest.mark.parametrize("text", REJECTED_DATES)
def test_t_norm_3_date_rejected(text: str) -> None:
    assert parse_date(text) is None


# --- T-NORM 4: business registration numbers (5.4) -----------------------------------------

ACCEPTED_BIZ_NOS = [
    # T-NORM 4: with and without hyphens
    ("214-86-12345", "2148612345"),
    ("2148612345", "2148612345"),
    ("0000000000", "0000000000"),
    # K40: NFKC, spaces around (K42), then ASCII digits, hyphen-minus and spaces only
    (" 214-86-12345 ", "2148612345"),
    ("214 86 12345", "2148612345"),
    ("214 - 86 - 12345", "2148612345"),
    ("214\t86\u300012345", "2148612345"),
    ("\u3000214-86-12345\u2028", "2148612345"),
    ("\uff11\uff12\uff13-\uff14\uff15-\uff16\uff17\uff18\uff19\uff10", "1234567890"),
    ("214\uff0d86\uff0d12345", "2148612345"),  # full-width hyphen-minus
    ("--2148612345--", "2148612345"),
]


@pytest.mark.parametrize(("text", "value"), ACCEPTED_BIZ_NOS)
def test_t_norm_4_k40_biz_no_accepted(text: str, value: str) -> None:
    assert normalize_biz_no(text) == value


REJECTED_BIZ_NOS = [
    # T-NORM 4: nine and eleven digits
    "214-86-1234",
    "214861234",
    "214-86-123456",
    "21486123456",
    "",
    "--",
    # K40: any character other than ASCII digits, hyphen-minus and spaces
    "2l4-86-123456",  # a letter l; ten digits are left, still malformed
    "2l4-86-12345",
    "214-86-1234O",
    "123.45.67890",
    "214.86.12345",
    "사업자 123-45-67890",  # a word before the number
    "214-86-12345a",
    "214\u201386\u201312345",  # en dashes
    "214\u201086\u201012345",  # U+2010 hyphen (NFKC keeps it)
    "214\u201186\u201112345",  # U+2011 non-breaking hyphen (NFKC gives U+2010)
    "214\u221286\u221212345",  # minus signs
    "214/86/12345",
    "(214)86-12345",
    "\u0662\u0661\u0664-\u0668\u0666-\u0661\u0662\u0663\u0664\u0665",  # Arabic-Indic
    # K42: U+001C to U+001F are not spaces
    "214\x1c86\x1c12345",
    "214-86-12345\x1f",
]


@pytest.mark.parametrize("text", REJECTED_BIZ_NOS)
def test_t_norm_4_k40_biz_no_rejected(text: str) -> None:
    assert normalize_biz_no(text) is None


def test_t_norm_4_biz_no_fields_in_a_document() -> None:
    doc = normalize(
        extraction(header(supplier_biz_no=read("214-86-1234"), buyer_biz_no=read("1058123456"))),
        [],
        UNIT_ALIASES,
    )
    assert doc.header.supplier_biz_no.verdict is Verdict.MALFORMED
    assert doc.header.supplier_biz_no.needs_check_in_summary()
    assert doc.header.buyer_biz_no.as_text() == "1058123456"


# --- T-NORM 5: item codes and code_key (5.4) -----------------------------------------------

CODE_KEYS = [
    ("AB-12", "AB12"),
    ("AB12", "AB12"),
    ("ab-12", "AB12"),
    ("AB 12", "AB12"),
    ("A B\t-1-2", "AB12"),
    ("AB\u201312", "AB\u201312"),  # an en dash is not a hyphen-minus
    ("\uff21\uff22-12", "\uff21\uff22" + "12"),  # full-width letters stay full-width
]


@pytest.mark.parametrize(("code", "key"), CODE_KEYS)
def test_t_norm_5_code_key(code: str, key: str) -> None:
    assert code_key(code) == key


K42_CODE_KEYS = [
    # K42: code_key removes White_Space characters, not U+001C to U+001F
    ("AB\u300012", "AB12"),
    ("AB\u00a012", "AB12"),
    ("\u2028AB-12\u1680", "AB12"),
    ("AB\x1c12", "AB\x1c12"),
    ("AB\x1f-12", "AB\x1f12"),
    ("\x1d\x1eAB12", "\x1d\x1eAB12"),
]


@pytest.mark.parametrize(("code", "key"), K42_CODE_KEYS)
def test_k42_code_key_spaces(code: str, key: str) -> None:
    assert code_key(code) == key


K42_CODE_STRIPS = [
    # (written, kept): surrounding White_Space removed, U+001C to U+001F kept, no NFKC
    ("\u3000AB-12\u00a0", "AB-12"),
    ("\u2028\x85AB-12\u205f", "AB-12"),
    ("\x1cAB-12\x1f", "\x1cAB-12\x1f"),
    ("\x1c", "\x1c"),
    ("\uff21\uff22-12", "\uff21\uff22-12"),  # full-width letters stay (no NFKC)
]


@pytest.mark.parametrize(("written", "kept"), K42_CODE_STRIPS)
@pytest.mark.parametrize("path", ["line:p1-1.item_code", "header.po_number", "header.doc_number"])
def test_k42_codes_lose_only_white_space_around(path: str, written: str, kept: str) -> None:
    field = normalize(extraction(), [FieldEdit(path, written)], UNIT_ALIASES).field(path)
    assert field.verdict is Verdict.READ  # not blank (K43)
    if field.kind is FieldKind.ITEM_CODE:
        assert field.as_code() == CodeValue(code=kept, key=code_key(kept))
    else:
        assert field.as_text() == kept


def test_k42_model_codes_lose_only_white_space_around() -> None:
    doc = normalize(
        extraction(
            header(po_number=read("\u3000PO-1001\x1c"), doc_number=read("\u00a0TS-1 ")),
            [line(item_code=read("\x1fEX-100\u3000"))],
        ),
        [],
        UNIT_ALIASES,
    )
    assert doc.header.po_number.as_text() == "PO-1001\x1c"
    assert doc.header.doc_number.as_text() == "TS-1"
    assert doc.line("p1-1").item_code.as_code() == CodeValue(code="\x1fEX-100", key="\x1fEX100")


def test_t_norm_5_same_code_key_is_not_the_same_code() -> None:
    first = line(1, 1, item_code=read("AB-12"))
    second = line(1, 2, item_code=read("AB12"))
    doc = normalize(extraction(lines=[first, second]), [], UNIT_ALIASES)
    a = doc.line("p1-1").item_code.as_code()
    b = doc.line("p1-2").item_code.as_code()
    assert a == CodeValue(code="AB-12", key="AB12")
    assert b == CodeValue(code="AB12", key="AB12")
    assert a.key == b.key
    assert a.code != b.code


def test_codes_and_numbers_only_lose_surrounding_whitespace() -> None:
    doc = normalize(
        extraction(
            header(po_number=read(" PO-1001 "), doc_number=read("\tTS-2611-06 ")),
            [line(item_code=read(" ab-12 "))],
        ),
        [],
        UNIT_ALIASES,
    )
    assert doc.header.po_number.as_text() == "PO-1001"
    assert doc.header.doc_number.as_text() == "TS-2611-06"
    assert doc.line("p1-1").item_code.as_code() == CodeValue(code="ab-12", key="AB12")


def test_text_fields_are_kept_as_written() -> None:
    doc = normalize(
        extraction(
            header(supplier_name=read(" 예시금속  (주) ")),
            [line(spec=read("SUS304  2T"), note=read("분할 납품"))],
        ),
        [],
        UNIT_ALIASES,
    )
    assert doc.header.supplier_name.as_text() == " 예시금속  (주) "
    assert doc.line("p1-1").spec.as_text() == "SUS304  2T"
    assert doc.line("p1-1").note.as_text() == "분할 납품"


# --- units (5.4) ---------------------------------------------------------------------------

UNITS = [
    ("EA", UnitValue(raw="EA", unit="EA")),
    ("ea", UnitValue(raw="ea", unit="EA")),
    ("개", UnitValue(raw="개", unit="EA")),
    ("박스", UnitValue(raw="박스", unit="BOX")),
    # not in the alias table: unknown unit, still a read value
    ("Ea", UnitValue(raw="Ea", unit=None)),
    (" EA", UnitValue(raw=" EA", unit=None)),
    ("\uff25\uff21", UnitValue(raw="\uff25\uff21", unit=None)),  # full-width EA
    ("상자", UnitValue(raw="상자", unit=None)),
]


@pytest.mark.parametrize(("text", "value"), UNITS)
def test_unit(text: str, value: UnitValue) -> None:
    doc = normalize(extraction(lines=[line(unit=read(text))]), [], UNIT_ALIASES)
    unit = doc.line("p1-1").unit
    assert unit.verdict is Verdict.READ
    assert unit.as_unit() == value
    assert not unit.needs_check_in_summary()
    assert not unit.is_not_read()


# --- K24: the evidence check of the model's numbers and dates -------------------------------

QTY_EVIDENCE = [
    # (value, evidence_text, verdict, number)
    ("60", "60", Verdict.READ, Fraction(60)),
    ("1200", "1,200", Verdict.READ, Fraction(1200)),
    ("1200", "₩1,200원", Verdict.READ, Fraction(1200)),
    ("1200", "\uff11\uff0c\uff12\uff10\uff10", Verdict.READ, Fraction(1200)),
    ("12.5", "12.50", Verdict.READ, Fraction(25, 2)),
    ("12.50", "12.5", Verdict.READ, Fraction(25, 2)),
    ("007", "7", Verdict.READ, Fraction(7)),
    ("1,200", "1200", Verdict.READ, Fraction(1200)),  # K23: the value's convention is no check
    ("1200", "1.200", Verdict.EVIDENCE_MISMATCH, None),  # 1.2 is not 1200
    ("1200", "1,201", Verdict.EVIDENCE_MISMATCH, None),
    ("1200", "1200 EA", Verdict.EVIDENCE_MISMATCH, None),  # evidence does not normalize
    ("1200", "", Verdict.EVIDENCE_MISMATCH, None),
    ("1200", None, Verdict.EVIDENCE_MISMATCH, None),
    ("1.200.000", "1.200.000", Verdict.MALFORMED, None),  # the value is looked at first
    ("1O0", "100", Verdict.MALFORMED, None),
    ("60 EA", "60 EA", Verdict.MALFORMED, None),
    ("", "60", Verdict.MALFORMED, None),
]


@pytest.mark.parametrize(("value", "evidence", "verdict", "number"), QTY_EVIDENCE)
def test_t_norm_6_k24_number_evidence(
    value: str, evidence: str | None, verdict: Verdict, number: Fraction | None
) -> None:
    doc = normalize(extraction(lines=[line(qty=read_ev(value, evidence))]), [], UNIT_ALIASES)
    qty = doc.line("p1-1").qty
    assert qty.source is Source.MODEL
    assert qty.verdict is verdict
    assert qty.as_number() == number
    assert qty.is_not_read() is (verdict is not Verdict.READ)
    assert qty.needs_check_in_summary() is (verdict is not Verdict.READ)


DATE_EVIDENCE = [
    ("2026-11-17", "2026-11-17", Verdict.READ, date(2026, 11, 17)),
    ("2026-11-17", "2026. 11. 17.", Verdict.READ, date(2026, 11, 17)),
    ("2026-11-17", "2026년 11월 17일", Verdict.READ, date(2026, 11, 17)),
    ("2026-11-17", "26.11.17", Verdict.READ, date(2026, 11, 17)),
    ("2026.11.17", "2026-11-17", Verdict.READ, date(2026, 11, 17)),
    ("2026-11-17", "2026-11-18", Verdict.EVIDENCE_MISMATCH, None),
    ("2026-11-17", "11/17", Verdict.EVIDENCE_MISMATCH, None),
    ("2026-11-17", None, Verdict.EVIDENCE_MISMATCH, None),
    ("2026-02-30", "2026-02-30", Verdict.MALFORMED, None),
    ("11/17", "11/17", Verdict.MALFORMED, None),
]


@pytest.mark.parametrize(("value", "evidence", "verdict", "day"), DATE_EVIDENCE)
def test_t_norm_6_k24_date_evidence(
    value: str, evidence: str | None, verdict: Verdict, day: date | None
) -> None:
    doc = normalize(extraction(header(issue_date=read_ev(value, evidence))), [], UNIT_ALIASES)
    issue_date = doc.header.issue_date
    assert issue_date.verdict is verdict
    assert issue_date.as_date() == day
    assert issue_date.needs_check_in_summary() is (verdict is not Verdict.READ)


def test_evidence_is_not_checked_for_other_kinds() -> None:
    doc = normalize(
        extraction(
            header(
                supplier_biz_no=read_ev("214-86-12345", "999"),
                po_number=read_ev("PO-1001", None),
                doc_number=read_ev("TS-1", "TS-2"),
            ),
            [line(item_code=read_ev("EX-100", "XX"), unit=read_ev("EA", None))],
        ),
        [],
        UNIT_ALIASES,
    )
    assert doc.header.supplier_biz_no.verdict is Verdict.READ
    assert doc.header.po_number.verdict is Verdict.READ
    assert doc.header.doc_number.verdict is Verdict.READ
    assert doc.line("p1-1").item_code.verdict is Verdict.READ
    assert doc.line("p1-1").unit.verdict is Verdict.READ


def test_model_status_decides_before_the_value() -> None:
    stray = Field(status=FieldStatus.ABSENT, value="60", evidence_text="60", page=None, bbox=None)
    doc = normalize(
        extraction(lines=[line(qty=stray, unit_price=read_ev(None, "1,000"))]), [], UNIT_ALIASES
    )
    assert doc.line("p1-1").qty.verdict is Verdict.ABSENT  # "read가 아니면 value를 읽지 않는다"
    assert doc.line("p1-1").unit_price.verdict is Verdict.MALFORMED  # read without a value


# --- T-NORM 6: evidence mismatch, absent and unreadable, then a person's edit ---------------


def test_t_norm_6_evidence_mismatch_then_edit() -> None:
    result = extraction(lines=[line(qty=read_ev("60", "50"))])
    before = normalize(result, [], UNIT_ALIASES).line("p1-1").qty
    assert before.verdict is Verdict.EVIDENCE_MISMATCH
    assert before.is_not_read()
    assert before.needs_check_in_summary()
    assert before.as_number() is None

    # the edit is read without looking at the evidence, and is not "확인 필요" (K5)
    after = normalize(result, [FieldEdit("line:p1-1.qty", "60")], UNIT_ALIASES).line("p1-1").qty
    assert after.source is Source.HUMAN
    assert after.verdict is Verdict.READ
    assert after.as_number() == Fraction(60)
    assert not after.is_not_read()
    assert not after.needs_check_in_summary()


def test_t_norm_6_absent_then_edit_is_read_and_not_needs_check() -> None:
    result = extraction(header(supply_amount=absent()))
    before = normalize(result, [], UNIT_ALIASES).header.supply_amount
    assert before.verdict is Verdict.ABSENT
    assert before.is_not_read()
    assert not before.needs_check_in_summary()  # absent is "읽지 못함" but not "확인 필요"
    after = normalize(
        result, [FieldEdit("header.supply_amount", "60,000")], UNIT_ALIASES
    ).header.supply_amount
    assert after.verdict is Verdict.READ
    assert after.as_number() == Fraction(60000)
    assert not after.needs_check_in_summary()


def test_t_norm_6_unreadable_then_edit_is_read_but_needs_check() -> None:
    # the masked qty: unreadable, then a person fills it in (K4 second kind)
    result = extraction(lines=[line(qty=unreadable())])
    before = normalize(result, [], UNIT_ALIASES).line("p1-1").qty
    assert before.verdict is Verdict.UNREADABLE
    assert before.is_not_read()
    assert before.needs_check_in_summary()
    after = normalize(result, [FieldEdit("line:p1-1.qty", "60")], UNIT_ALIASES).line("p1-1").qty
    assert after.verdict is Verdict.READ
    assert after.as_number() == Fraction(60)
    assert not after.is_not_read()  # rules and checks use the fixed value
    assert after.needs_check_in_summary()  # but it stays "확인 필요"


def test_unreadable_then_malformed_edit() -> None:
    result = extraction(lines=[line(qty=unreadable())])
    qty = normalize(result, [FieldEdit("line:p1-1.qty", "6O")], UNIT_ALIASES).line("p1-1").qty
    assert qty.source is Source.HUMAN
    assert qty.verdict is Verdict.MALFORMED
    assert qty.is_not_read()
    assert qty.needs_check_in_summary()


@pytest.mark.parametrize(
    "model_field",
    [read("60"), read_ev("60", "61"), read_ev("6O", "6O"), absent()],
)
def test_t_norm_6_k5_edit_of_other_than_unreadable_is_not_needs_check(model_field: Field) -> None:
    result = extraction(lines=[line(qty=model_field)])
    qty = normalize(result, [FieldEdit("line:p1-1.qty", "60")], UNIT_ALIASES).line("p1-1").qty
    assert qty.verdict is Verdict.READ
    assert qty.as_number() == Fraction(60)
    assert not qty.needs_check_in_summary()


def test_malformed_edit_is_needs_check_whatever_the_model_said() -> None:
    qty = normalize(extraction(), [FieldEdit("line:p1-1.qty", "1.200.000")], UNIT_ALIASES)
    field = qty.line("p1-1").qty
    assert field.verdict is Verdict.MALFORMED
    assert field.needs_check_in_summary()
    assert field.model_field.value == "60"


# --- T-NORM 7: the edit covers the model's value, both are kept, the last edit wins -------


def test_t_norm_7_edit_covers_model_value_and_both_are_kept() -> None:
    result = extraction(lines=[line(qty=read_ev("60", "60"))])
    doc = normalize(
        result,
        [
            FieldEdit("line:p1-1.qty", "50"),
            FieldEdit("header.po_number", "PO-2002"),
            FieldEdit("line:p1-1.qty", "1,070"),
        ],
        UNIT_ALIASES,
    )
    qty = doc.line("p1-1").qty
    assert qty.source is Source.HUMAN
    assert qty.edit == "1,070"  # the last edit for the path, as written
    assert qty.as_number() == Fraction(1070)
    assert qty.model_field.status is FieldStatus.READ  # the model's output is kept unchanged
    assert qty.model_field.value == "60"
    assert qty.model_field.evidence_text == "60"
    assert doc.header.po_number.as_text() == "PO-2002"
    assert doc.header.po_number.model_field.value == "PO-1001"
    # fields without an edit stay the model's
    assert doc.line("p1-1").amount.source is Source.MODEL
    assert doc.line("p1-1").amount.edit is None


# --- T-NORM 8: the due date -----------------------------------------------------------------


def test_t_norm_8_malformed_due_date_is_not_needs_check() -> None:
    doc = normalize(
        extraction(header(due_date=read("11/30"), issue_date=read("11/13"))), [], UNIT_ALIASES
    )
    due = doc.header.due_date
    assert due.verdict is Verdict.MALFORMED
    assert not due.needs_check_in_summary()  # 5.7, K34: the summary leaves it out
    # 5.4: only shown (the verdict says malformed); T-NORM 8: not "확인 필요"
    assert not due.needs_check_on_screen()
    assert not due.is_not_read()  # 5.4: not put into "읽지 못함"
    # the issue date with the same form counts for the summary
    assert doc.header.issue_date.verdict is Verdict.MALFORMED
    assert doc.header.issue_date.needs_check_in_summary()
    assert doc.header.issue_date.needs_check_on_screen()


@pytest.mark.parametrize(
    ("model_field", "verdict"),
    [
        (unreadable(), Verdict.UNREADABLE),
        (read_ev("2026-11-30", "2026-12-01"), Verdict.EVIDENCE_MISMATCH),
    ],
    ids=["unreadable", "evidence-mismatch"],
)
def test_t_norm_8_due_date_is_shown_but_not_counted(model_field: Field, verdict: Verdict) -> None:
    doc = normalize(extraction(header(due_date=model_field)), [], UNIT_ALIASES)
    due = doc.header.due_date
    assert due.verdict is verdict
    assert due.is_not_read()
    assert due.needs_check_on_screen()  # the screen shows the state
    assert not due.needs_check_in_summary()  # the summary does not count it
    assert not doc.header.needs_check_in_summary()


def test_t_norm_8_due_date_fixed_from_unreadable() -> None:
    edited = normalize(
        extraction(header(due_date=unreadable())),
        [FieldEdit("header.due_date", "2026-11-30")],
        UNIT_ALIASES,
    ).header.due_date
    assert edited.as_date() == date(2026, 11, 30)
    assert edited.needs_check_on_screen()  # K4: filled in by a person
    assert not edited.needs_check_in_summary()


@pytest.mark.parametrize(
    ("model_field", "edit"),
    [
        (read("2026-11-30"), "11/30"),  # read, then a malformed edit
        (unreadable(), "2026-02-30"),  # covered, then a day that does not exist
        (absent(), ""),  # a blank edit (K43)
    ],
    ids=["read-then-malformed", "unreadable-then-malformed", "absent-then-blank"],
)
def test_t_norm_8_malformed_due_date_edit_is_not_needs_check(model_field: Field, edit: str) -> None:
    due = normalize(
        extraction(header(due_date=model_field)),
        [FieldEdit("header.due_date", edit)],
        UNIT_ALIASES,
    ).header.due_date
    assert due.source is Source.HUMAN
    assert due.verdict is Verdict.MALFORMED
    assert not due.needs_check_on_screen()
    assert not due.needs_check_in_summary()


def test_absent_due_date_is_neither() -> None:
    due = normalize(extraction(), [], UNIT_ALIASES).header.due_date
    assert due.verdict is Verdict.ABSENT
    assert due.is_not_read()
    assert not due.needs_check_on_screen()
    assert not due.needs_check_in_summary()


def test_screen_and_summary_agree_except_for_the_due_date() -> None:
    lines = [
        line(1, 1, qty=unreadable(), spec=read_ev("SUS304 2T", None), note=read("x")),
        line(1, 2, unit_price=read("1.2.3"), amount=read_ev("60000", "6,000")),
    ]
    head = header(supplier_name=unreadable(), tax_amount=absent(), due_date=unreadable())
    doc = normalize(extraction(head, lines), [FieldEdit("line:p1-1.qty", "60")], UNIT_ALIASES)
    for field in doc.fields():
        if field.name == "due_date":
            continue
        assert field.needs_check_in_summary() is field.needs_check_on_screen(), field.path


def test_is_not_read_and_absent() -> None:
    # R10's total needs "absent가 아닌 읽지 못함": the verdict tells absent apart
    doc = normalize(
        extraction(header(total_amount=absent(), supply_amount=unreadable())), [], UNIT_ALIASES
    )
    total, supply = doc.header.total_amount, doc.header.supply_amount
    assert total.is_not_read()
    assert total.verdict is Verdict.ABSENT
    assert supply.is_not_read()
    assert supply.verdict is not Verdict.ABSENT


# --- edit paths -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "line:p9-1.qty",  # no such line
        "line:p1-2.qty",
        "header.nope",  # no such field
        "line:p1-1.nope",
        "header.qty",  # a line field under the header
        "line:p1-1.supply_amount",  # a header field under a line
        "lines:p1-1.qty",
        "line:p1-1",
        "line:p0-1.qty",
        "header.",
        "",
        # the contract's parser takes a final newline; the path must be exactly the form
        "header.po_number\n",
        "line:p1-1.qty\n",
        " header.po_number",
        "header.po_number ",
    ],
)
def test_bad_edit_path_is_refused(path: str) -> None:
    with pytest.raises(EditPathError):
        normalize(extraction(), [FieldEdit(path, "1")], UNIT_ALIASES)
    with pytest.raises(ValueError, match=r"."):
        normalize(extraction(), [FieldEdit(path, "1")], UNIT_ALIASES)


def test_lookup_by_a_path_with_a_final_newline_is_refused() -> None:
    doc = normalize(extraction(), [], UNIT_ALIASES)
    assert doc.field("header.po_number") is doc.header.po_number
    with pytest.raises(EditPathError):
        doc.field("header.po_number\n")


def test_a_bad_path_is_refused_even_when_a_later_edit_follows() -> None:
    edits = [FieldEdit("line:p9-1.qty", "1"), FieldEdit("line:p1-1.qty", "1")]
    with pytest.raises(EditPathError):
        normalize(extraction(), edits, UNIT_ALIASES)


# --- edits of the other kinds ---------------------------------------------------------------


def test_edits_of_each_kind() -> None:
    doc = normalize(
        extraction(),
        [
            FieldEdit("header.issue_date", "2026년 11월 20일"),
            FieldEdit("header.supplier_biz_no", "312-81-45678"),
            FieldEdit("header.supplier_name", "예시상사"),
            FieldEdit("line:p1-1.unit", "박스"),
            FieldEdit("line:p1-1.item_code", " sm-77 "),
            FieldEdit("line:p1-1.unit_price", "₩ 1,016"),
        ],
        UNIT_ALIASES,
    )
    assert doc.header.issue_date.as_date() == date(2026, 11, 20)
    assert doc.header.supplier_biz_no.as_text() == "3128145678"
    assert doc.header.supplier_name.as_text() == "예시상사"
    assert doc.line("p1-1").unit.as_unit() == UnitValue(raw="박스", unit="BOX")
    assert doc.line("p1-1").item_code.as_code() == CodeValue(code="sm-77", key="SM77")
    assert doc.line("p1-1").unit_price.as_number() == Fraction(1016)
    assert all(f.source is Source.HUMAN for f in [doc.header.issue_date, doc.line("p1-1").unit])


def test_edit_to_an_unknown_unit_is_read_with_unknown_unit() -> None:
    unit = normalize(extraction(), [FieldEdit("line:p1-1.unit", "상자")], UNIT_ALIASES)
    field = unit.line("p1-1").unit
    assert field.verdict is Verdict.READ
    assert field.as_unit() == UnitValue(raw="상자", unit=None)
    assert not field.needs_check_in_summary()


BLANKS = ["", " ", "\t\u3000", "\u2028", "\u00a0\u1680", "\x85", "\r\n"]
EVERY_KIND_PATHS = [
    "line:p1-1.qty",  # number
    "header.supply_amount",  # number
    "header.issue_date",  # date
    "header.due_date",  # date
    "header.buyer_biz_no",  # business number
    "line:p1-1.unit",  # unit
    "line:p1-1.item_code",  # item code
    "header.po_number",  # PO number
    "header.doc_number",  # document number
    "header.supplier_name",  # text
    "line:p1-1.note",  # text
]


@pytest.mark.parametrize("path", EVERY_KIND_PATHS)
@pytest.mark.parametrize("value", BLANKS)
def test_k43_blank_edit_is_malformed_for_every_kind(path: str, value: str) -> None:
    field = normalize(extraction(), [FieldEdit(path, value)], UNIT_ALIASES).field(path)
    assert field.source is Source.HUMAN
    assert field.edit == value  # the person's text is kept
    assert field.verdict is Verdict.MALFORMED
    assert field.value is None
    if field.name == "due_date":
        # 5.4, T-NORM 8: a malformed due date is only shown, on screen and in the summary
        assert not field.needs_check_on_screen()
        assert not field.needs_check_in_summary()
        assert not field.is_not_read()
    else:
        assert field.needs_check_on_screen()
        assert field.is_not_read()
        assert field.needs_check_in_summary()


def test_k43_kinds_are_all_covered() -> None:
    assert {FIELD_KINDS[path.rsplit(".", 1)[1]] for path in EVERY_KIND_PATHS} == set(FieldKind)


@pytest.mark.parametrize("value", ["\x1c", "\x1f\x1d"])
def test_k43_k42_separator_controls_are_not_blank(value: str) -> None:
    # U+001C to U+001F are not White_Space: a text edit of them is text, not blank
    doc = normalize(extraction(), [FieldEdit("header.supplier_name", value)], UNIT_ALIASES)
    assert doc.header.supplier_name.verdict is Verdict.READ
    assert doc.header.supplier_name.as_text() == value
    assert not is_blank(value)


def test_k43_is_blank() -> None:
    assert is_blank("")
    assert is_blank(" \t\n\u3000\u2028\u205f")
    assert not is_blank("0")
    assert not is_blank("\u200b")  # zero-width space is not White_Space


def test_k43_no_character_outside_white_space_is_blank_under_nfkc() -> None:
    # why is_blank needs no NFKC: no code point outside White_Space becomes only spaces
    space = set(WHITE_SPACE)
    turns_blank = [
        hex(code)
        for code in range(0x110000)
        if chr(code) not in space
        and unicodedata.normalize("NFKC", chr(code)).strip(WHITE_SPACE) == ""
    ]
    assert turns_blank == []


def test_no_nfkc_on_text_and_code_values(monkeypatch: pytest.MonkeyPatch) -> None:
    # K42, K43: NFKC is only for numbers, dates and business numbers
    seen: list[str] = []
    real = unicodedata.normalize

    def counting(form: Literal["NFC", "NFD", "NFKC", "NFKD"], text: str) -> str:
        seen.append(text)
        return real(form, text)

    monkeypatch.setattr(unicodedata, "normalize", counting)
    marks = {
        "header.supplier_name": "\uc608\uc2dc\u0315\u0300 one",
        "header.delivery_place": "\ub0a9\ud488\u0315 two",
        "header.doc_number": "TS\u0315-3",
        "header.po_number": "PO\u0315-4",
        "line:p1-1.item_code": "EX\u0315-5",
        "line:p1-1.item_name": "\ube0c\ub798\ud0b7\u0315 six",
        "line:p1-1.spec": "SUS\u0315 seven",
        "line:p1-1.unit": "E\u0315A",
        "line:p1-1.note": "\u3000\u2028\u3000",  # blank: K43 without NFKC
        "line:p1-1.qty": "\uff16\uff10",  # a number: NFKC is expected here
    }
    doc = normalize(
        extraction(), [FieldEdit(path, value) for path, value in marks.items()], UNIT_ALIASES
    )
    for path, value in marks.items():
        if path == "line:p1-1.qty":
            assert value in seen
            assert doc.field(path).as_number() == Fraction(60)
        else:
            assert value not in seen, path
    # the model's text and code values are not NFKC'd either
    for model_value in ["TS-2611-06", "\uc608\uc2dc\uae08\uc18d", "PO-1001"]:
        assert model_value not in seen
    assert doc.line("p1-1").note.verdict is Verdict.MALFORMED  # the blank edit


def test_edit_reaches_only_its_own_line() -> None:
    lines = [line(1, 1), line(1, 2), line(2, 1)]
    doc = normalize(extraction(lines=lines), [FieldEdit("line:p1-2.qty", "70")], UNIT_ALIASES)
    assert doc.line("p1-2").qty.as_number() == Fraction(70)
    assert doc.line("p1-2").qty.source is Source.HUMAN
    for other in ("p1-1", "p2-1"):
        assert doc.line(other).qty.source is Source.MODEL
        assert doc.line(other).qty.as_number() == Fraction(60)
    assert doc.line("p1-2").amount.source is Source.MODEL


# --- K34: fields no rule uses are "확인 필요" too, except the due date -----------------------


@pytest.mark.parametrize(
    "path",
    [
        "header.supplier_name",
        "header.buyer_name",
        "header.delivery_place",
        "line:p1-1.item_name",
        "line:p1-1.spec",
        "line:p1-1.note",
    ],
)
def test_k34_unreadable_text_field_needs_check(path: str) -> None:
    parsed_line = path.startswith("line:")
    name = path.rsplit(".", 1)[1]
    result = (
        extraction(lines=[line_from({name: unreadable()})])
        if parsed_line
        else extraction(header(**{name: unreadable()}))
    )
    doc = normalize(result, [], UNIT_ALIASES)
    field = doc.field(path)
    assert field.verdict is Verdict.UNREADABLE
    assert field.needs_check_in_summary()
    if parsed_line:
        assert doc.line("p1-1").needs_check_in_summary()
        assert not doc.header.needs_check_in_summary()
    else:
        assert doc.header.needs_check_in_summary()
        assert not doc.line("p1-1").needs_check_in_summary()


def test_clean_document_has_nothing_to_check() -> None:
    doc = normalize(extraction(), [], UNIT_ALIASES)
    assert all(f.verdict is Verdict.READ or f.verdict is Verdict.ABSENT for f in doc.fields())
    assert not any(f.needs_check_in_summary() for f in doc.fields())
    assert not doc.header.needs_check_in_summary()
    assert not doc.line("p1-1").needs_check_in_summary()


# --- the shape of NormalizedDoc -------------------------------------------------------------


def test_document_keeps_doc_type_and_line_order() -> None:
    lines = [line(1, 1), line(1, 2), line(2, 1)]
    doc = normalize(extraction(lines=lines, doc_type=DocType.PURCHASE_ORDER), [], UNIT_ALIASES)
    assert doc.doc_type is DocType.PURCHASE_ORDER
    assert [ln.line_id for ln in doc.lines] == ["p1-1", "p1-2", "p2-1"]
    assert [ln.page for ln in doc.lines] == [1, 1, 2]
    assert [f.name for f in doc.header.fields()] == list(HEADER_FIELDS)
    assert [f.name for f in doc.lines[0].fields()] == list(LINE_FIELDS)
    paths = [f.path for f in doc.fields()]
    assert paths[0] == "header.doc_number"
    assert paths[len(HEADER_FIELDS)] == "line:p1-1.item_code"
    assert paths[-1] == "line:p2-1.note"
    assert len(paths) == len(HEADER_FIELDS) + 3 * len(LINE_FIELDS)
    assert doc.field("line:p2-1.qty") is doc.lines[2].qty
    assert doc.field("header.tax_amount") is doc.header.tax_amount
    with pytest.raises(KeyError):
        doc.line("p3-1")
    with pytest.raises(EditPathError):
        doc.field("line:p3-1.qty")


def test_typed_access_refuses_another_kind() -> None:
    doc = normalize(extraction(), [], UNIT_ALIASES)
    with pytest.raises(TypeError):
        doc.header.supply_amount.as_date()
    with pytest.raises(TypeError):
        doc.header.issue_date.as_number()
    with pytest.raises(TypeError):
        doc.line("p1-1").item_code.as_text()
    with pytest.raises(TypeError):
        doc.line("p1-1").unit.as_code()
    with pytest.raises(TypeError):
        doc.line("p1-1").qty.as_unit()
