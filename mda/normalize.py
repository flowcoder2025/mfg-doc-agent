"""Value normalization (RULES.md 5.4): numbers, dates, business numbers, units and codes.

``normalize(result, edits, unit_aliases)`` turns an extraction result and the human edits
into a ``NormalizedDoc``. For every field it keeps where the value came from (the model or
a person), the model's status and original text, the person's original text, the
normalized value and a verdict. The checks (``mda/checks.py``), reconciliation, the
summary and the screens read only this.

The module is pure: it takes everything as arguments and imports no database, clock,
randomness, network or file module (``mda/reconcile.py`` imports it; see
``tools/repo_rules/reconcile_purity.py``).

Rulings of the coordinating session that RULES.md does not hold yet (K40 to K43, "주
세션의 해석, 계약 반영 전"; PLAN_v1.md chapter 12):

* K42 (주 세션의 해석, 계약 반영 전): every "공백" of 5.4 is a character with the Unicode
  White_Space property (``WHITE_SPACE``; not ``str.isspace``, which also takes U+001C to
  U+001F): the spaces of numbers, dates and business numbers (after NFKC), the
  surrounding spaces removed from item codes, PO numbers and document numbers, and the
  spaces ``code_key`` removes (no NFKC for those three and for ``code_key``). How many of
  them there are is not looked at where 5.4 says only "공백", except inside a date form:
  after a dot and after 년 and 월 there is one, as K41 says.
* K41 (주 세션의 해석, 계약 반영 전): dates are NFKC'd and stripped like numbers, then
  matched against the six forms. Inside a form: ``YYYY. M. D.`` has one optional space
  after each of the first two dots and an optional final dot; ``YYYY년 M월 D일`` has
  exactly one space after 년 and after 월; the other four have none. Month and day take two
  digits in ``YYYY-MM-DD``, ``YYYY.MM.DD``, ``YYYY/MM/DD`` and ``YY.MM.DD``, one or two in
  the other two forms. "One space" is one White_Space character (K42).
* K40 (주 세션의 해석, 계약 반영 전): a business number is NFKC'd and stripped; it is
  accepted only when what is left is ASCII digits, hyphen-minus (``-``, U+002D after NFKC)
  and spaces, with exactly ten digits. Any other character makes it malformed.
* K43 (주 세션의 해석, 계약 반영 전): a value a person wrote that is empty or only spaces
  (K42) is malformed for every kind. There is no way to clear a value. The test is on the
  text as written, without NFKC: NFKC is only for numbers, dates and business numbers, and
  no character outside White_Space becomes only spaces under NFKC, so the result is the
  same. A model value cannot be blank (the semantic check, K23); if one gets here it is
  malformed too.

How the written rules are read where they leave a detail open:

* Numbers: the whitespace next to ``₩``, ``\\`` and ``원`` may be a run of any length (K42),
  and a leading mark and the trailing ``원`` may both appear. Leading zeros count toward the
  15 digits; the decimal part has no length limit and any length is converted (no
  ``int()`` of more digits than Python's string conversion limit). NFKC comes first, so a
  character it turns into ASCII digits and separators is read as those (a circled one, a
  superscript two, a circled twenty one as ``21``, "digit one comma" as ``1,``); other
  scripts' digits stay and are malformed. ``1.200`` and ``6.000`` are decimals (1.2 and
  6); a thousands point is not accepted.
* Evidence (K24): a model number or date read with a null evidence text is "근거와 값이
  다름", since the evidence does not normalize.

Choices where RULES.md is silent (the narrower reading in each case):

* Units: the text is looked up in the alias map exactly as written (no stripping, no case
  folding). Spellings are data (RULES.md 4).
* ``code_key``: upper case (``str.upper``), then every K42 space and every ASCII
  hyphen-minus (``-``) removed. No NFKC.
* Text fields (names, item name, spec, note, delivery place) are kept exactly as written.
  RULES.md gives no normalization for them, and R5 compares item name and spec
  "글자 그대로".
* A model field with status ``read`` and a null value (the semantic check normally stops
  it) is malformed. A model field whose status is not ``read`` is not read for its value.
* ``due_date``: 5.4 leaves it out of "읽지 못함" when malformed (only shown), and 5.7 and
  K34 leave it out of the summary's "확인 필요". So there are two predicates:
  ``needs_check_on_screen`` (5.4's "확인 필요", the due date included, so the screen shows
  its state) and ``needs_check_in_summary`` (the due date left out).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from typing import Final, assert_never

from mdcontract.enums import DocType, FieldStatus
from mdcontract.extraction import ExtractionResult, Field, FieldPath, Line, parse_field_path

__all__ = [
    "DUE_DATE",
    "FIELD_KINDS",
    "WHITE_SPACE",
    "CodeValue",
    "EditPathError",
    "FieldEdit",
    "FieldKind",
    "NormalValue",
    "NormalizedDoc",
    "NormalizedField",
    "NormalizedHeader",
    "NormalizedLine",
    "Source",
    "UnitValue",
    "Verdict",
    "code_key",
    "is_blank",
    "normalize",
    "normalize_biz_no",
    "parse_date",
    "parse_number",
]


class FieldKind(StrEnum):
    """How a field's value is normalized (RULES.md 5.4)."""

    NUMBER = "number"
    """수: qty, unit_price, amount and the three totals. A ``Fraction``."""
    DATE = "date"
    """날짜. A ``datetime.date``."""
    BIZ_NO = "biz_no"
    """사업자등록번호. Ten ASCII digits."""
    UNIT = "unit"
    """단위. A ``UnitValue`` (the unit, or unknown)."""
    ITEM_CODE = "item_code"
    """품번. A ``CodeValue``: the code with surrounding spaces (K42) removed, and its key."""
    PO_NUMBER = "po_number"
    """발주번호. Surrounding spaces (K42) removed."""
    DOC_NUMBER = "doc_number"
    """문서 번호. Surrounding spaces (K42) removed (K10)."""
    TEXT = "text"
    """글: kept as written."""


FIELD_KINDS: Final[Mapping[str, FieldKind]] = {
    # header (FIELDS.md)
    "doc_number": FieldKind.DOC_NUMBER,
    "issue_date": FieldKind.DATE,
    "supplier_name": FieldKind.TEXT,
    "supplier_biz_no": FieldKind.BIZ_NO,
    "buyer_name": FieldKind.TEXT,
    "buyer_biz_no": FieldKind.BIZ_NO,
    "po_number": FieldKind.PO_NUMBER,
    "due_date": FieldKind.DATE,
    "delivery_place": FieldKind.TEXT,
    "supply_amount": FieldKind.NUMBER,
    "tax_amount": FieldKind.NUMBER,
    "total_amount": FieldKind.NUMBER,
    # line (FIELDS.md)
    "item_code": FieldKind.ITEM_CODE,
    "item_name": FieldKind.TEXT,
    "spec": FieldKind.TEXT,
    "unit": FieldKind.UNIT,
    "qty": FieldKind.NUMBER,
    "unit_price": FieldKind.NUMBER,
    "amount": FieldKind.NUMBER,
    "note": FieldKind.TEXT,
}
"""The kind of every header and line field. Header and line field names do not overlap."""

DUE_DATE: Final = "due_date"
"""The one field left out of "읽지 못함" when malformed and out of "확인 필요" (5.4, K34)."""


class Source(StrEnum):
    """Where the value in use came from (5.4: "어느 쪽이었는지를 항목마다 남긴다")."""

    MODEL = "model"
    HUMAN = "human"


class Verdict(StrEnum):
    """The verdict on a field after normalization. App-internal; not in the contract."""

    READ = "read"
    """읽은 값: the normalized value is set."""
    ABSENT = "absent"
    """The model said the value is not on the document, and nobody edited it."""
    UNREADABLE = "unreadable"
    """The model said the value is covered, and nobody edited it."""
    MALFORMED = "malformed"
    """꼴이 맞지 않음: the value in use does not normalize."""
    EVIDENCE_MISMATCH = "evidence_mismatch"
    """근거와 값이 다름: a model number or date whose evidence does not normalize to it."""


@dataclass(frozen=True, slots=True)
class UnitValue:
    """A normalized unit. ``unit`` is None for an unknown unit (모르는 단위)."""

    raw: str
    unit: str | None


@dataclass(frozen=True, slots=True)
class CodeValue:
    """A normalized item code.

    ``code`` is what the rules compare. ``key`` (``code_key``) is only for finding
    candidates; two codes with the same key are not the same item (5.4).
    """

    code: str
    key: str


type NormalValue = Fraction | date | str | UnitValue | CodeValue
"""A normalized value: ``Fraction`` (NUMBER), ``date`` (DATE), ``str`` (BIZ_NO,
PO_NUMBER, DOC_NUMBER, TEXT), ``UnitValue`` (UNIT), ``CodeValue`` (ITEM_CODE)."""


@dataclass(frozen=True, slots=True)
class FieldEdit:
    """A value a person wrote for one field (the ``FieldEdit`` row as a plain value).

    ``path`` is ``header.<field>`` or ``line:<line_id>.<field>`` (RULES.md 4).
    """

    path: str
    value: str


class EditPathError(ValueError):
    """An edit path that is not of the two forms, or names a field or line that does not
    exist. Raised before anything is normalized."""


@dataclass(frozen=True, slots=True)
class NormalizedField:
    """One field after normalization.

    ``model_field`` is the model's output unchanged (status, value and evidence text as
    written). ``edit`` is the person's value as written, when the field was edited (the
    last edit for its path). ``value`` is set exactly when ``verdict`` is ``READ``.
    """

    name: str
    line_id: str | None
    kind: FieldKind
    source: Source
    model_field: Field
    edit: str | None
    verdict: Verdict
    value: NormalValue | None

    @property
    def path(self) -> str:
        return str(FieldPath(field=self.name, line_id=self.line_id))

    def is_not_read(self) -> bool:
        """Whether the field is "읽지 못함" (5.4): absent, unreadable, malformed or evidence
        mismatch. This is the condition of the rules' and checks' "읽지 못함" rows.

        A malformed due date is not (5.4: it is only shown). A field a person fixed from
        unreadable is a read value and is not "읽지 못함" (K4): rules and checks use the
        fixed value. Not to be confused with ``Verdict.UNREADABLE`` (the model said the value
        is covered), which is one of the four.

        Where a rule must tell absent from the other three (R10's total: "absent가 아닌
        읽지 못함"; C2's target: supply and tax "둘 다 absent"), look at the verdict:
        ``verdict is Verdict.ABSENT`` is absent, and ``is_not_read()`` with any other
        verdict is "absent가 아닌 읽지 못함".
        """
        match self.verdict:
            case Verdict.READ:
                return False
            case Verdict.ABSENT | Verdict.UNREADABLE | Verdict.EVIDENCE_MISMATCH:
                return True
            case Verdict.MALFORMED:
                return self.name != DUE_DATE
            case _:
                assert_never(self.verdict)

    def needs_check_on_screen(self) -> bool:
        """Whether the screen marks the field "확인 필요" (5.4, K4, K5), the due date included.

        Unreadable, malformed or evidence mismatch now; or the model said unreadable and a
        person filled the value in. A field a person fixed from absent, read, malformed or
        evidence mismatch is not (K5).

        The due date is included when it is covered, its evidence differs, or a person
        filled it in after the model said unreadable. A malformed due date is not "확인
        필요" (5.4: it is only shown, which the verdict does; T-NORM 8), whether the model's
        value or a person's (a blank edit included). The summary does not count the due date
        at all (see ``needs_check_in_summary``).
        """
        match self.verdict:
            case Verdict.UNREADABLE | Verdict.EVIDENCE_MISMATCH:
                return True
            case Verdict.MALFORMED:
                return self.name != DUE_DATE
            case Verdict.ABSENT:
                return False
            case Verdict.READ:
                return (
                    self.source is Source.HUMAN
                    and self.model_field.status is FieldStatus.UNREADABLE
                )
            case _:
                assert_never(self.verdict)

    def needs_check_in_summary(self) -> bool:
        """Whether the field counts for the summary's "확인 필요" condition (5.7, K34).

        ``needs_check_on_screen`` without the due date ("확인 필요 항목이 있음(납기 제외)").
        Fields no rule uses (names, item name, spec, note, delivery place) count (K34).
        """
        return self.name != DUE_DATE and self.needs_check_on_screen()

    def _require(self, *kinds: FieldKind) -> None:
        if self.kind not in kinds:
            raise TypeError(f"{self.path} is a {self.kind.value} field")

    def as_number(self) -> Fraction | None:
        """The number, or None when it was not read. NUMBER fields only."""
        self._require(FieldKind.NUMBER)
        return self.value if isinstance(self.value, Fraction) else None

    def as_date(self) -> date | None:
        """The date, or None when it was not read. DATE fields only."""
        self._require(FieldKind.DATE)
        return self.value if isinstance(self.value, date) else None

    def as_text(self) -> str | None:
        """The text, or None when it was not read. BIZ_NO, PO_NUMBER, DOC_NUMBER and TEXT
        fields only."""
        self._require(FieldKind.BIZ_NO, FieldKind.PO_NUMBER, FieldKind.DOC_NUMBER, FieldKind.TEXT)
        return self.value if isinstance(self.value, str) else None

    def as_unit(self) -> UnitValue | None:
        """The unit (possibly unknown), or None when it was not read. UNIT fields only."""
        self._require(FieldKind.UNIT)
        return self.value if isinstance(self.value, UnitValue) else None

    def as_code(self) -> CodeValue | None:
        """The item code and its key, or None when it was not read. ITEM_CODE only."""
        self._require(FieldKind.ITEM_CODE)
        return self.value if isinstance(self.value, CodeValue) else None


@dataclass(frozen=True, slots=True)
class NormalizedHeader:
    """The normalized header fields (FIELDS.md order)."""

    doc_number: NormalizedField
    issue_date: NormalizedField
    supplier_name: NormalizedField
    supplier_biz_no: NormalizedField
    buyer_name: NormalizedField
    buyer_biz_no: NormalizedField
    po_number: NormalizedField
    due_date: NormalizedField
    delivery_place: NormalizedField
    supply_amount: NormalizedField
    tax_amount: NormalizedField
    total_amount: NormalizedField

    def fields(self) -> tuple[NormalizedField, ...]:
        """All header fields in the order of ``HEADER_FIELDS``."""
        return (
            self.doc_number,
            self.issue_date,
            self.supplier_name,
            self.supplier_biz_no,
            self.buyer_name,
            self.buyer_biz_no,
            self.po_number,
            self.due_date,
            self.delivery_place,
            self.supply_amount,
            self.tax_amount,
            self.total_amount,
        )

    def needs_check_in_summary(self) -> bool:
        """Whether any header field counts for the summary's "확인 필요" (the due date does
        not)."""
        return any(f.needs_check_in_summary() for f in self.fields())


@dataclass(frozen=True, slots=True)
class NormalizedLine:
    """One normalized line (FIELDS.md order)."""

    line_id: str
    page: int
    item_code: NormalizedField
    item_name: NormalizedField
    spec: NormalizedField
    unit: NormalizedField
    qty: NormalizedField
    unit_price: NormalizedField
    amount: NormalizedField
    note: NormalizedField

    def fields(self) -> tuple[NormalizedField, ...]:
        """All line fields in the order of ``LINE_FIELDS``."""
        return (
            self.item_code,
            self.item_name,
            self.spec,
            self.unit,
            self.qty,
            self.unit_price,
            self.amount,
            self.note,
        )

    def needs_check_in_summary(self) -> bool:
        """Whether any field of this line counts for the summary's "확인 필요"."""
        return any(f.needs_check_in_summary() for f in self.fields())


@dataclass(frozen=True, slots=True)
class NormalizedDoc:
    """A normalized document: the extraction's ``doc_type``, header and lines in order."""

    doc_type: DocType
    header: NormalizedHeader
    lines: tuple[NormalizedLine, ...]

    def fields(self) -> Iterator[NormalizedField]:
        """Every field: the header, then each line in document order."""
        yield from self.header.fields()
        for line in self.lines:
            yield from line.fields()

    def line(self, line_id: str) -> NormalizedLine:
        """The line with this id. Raises ``KeyError`` when there is none."""
        for line in self.lines:
            if line.line_id == line_id:
                return line
        raise KeyError(line_id)

    def field(self, path: str) -> NormalizedField:
        """The field at an edit path. Raises ``EditPathError`` when there is none."""
        parsed = _parse_path(path, {line.line_id for line in self.lines})
        fields = (
            self.header.fields() if parsed.line_id is None else self.line(parsed.line_id).fields()
        )
        for found in fields:
            if found.name == parsed.field:
                return found
        raise EditPathError(f"no field at {path!r}")


# --- the parsers -------------------------------------------------------------------------

WHITE_SPACE: Final = (
    "\u0009\u000a\u000b\u000c\u000d"  # 0009..000D  <control-0009>..<control-000D>
    " "  # 0020  SPACE
    "\u0085"  # 0085  <control-0085>
    " "  # 00A0  NO-BREAK SPACE
    " "  # 1680  OGHAM SPACE MARK
    "           "  # 2000..200A
    " "  # 2028  LINE SEPARATOR
    " "  # 2029  PARAGRAPH SEPARATOR
    " "  # 202F  NARROW NO-BREAK SPACE
    " "  # 205F  MEDIUM MATHEMATICAL SPACE
    "　"  # 3000  IDEOGRAPHIC SPACE
)
"""K42 (주 세션의 해석, 계약 반영 전): every "공백" of 5.4 (numbers, dates and business
numbers after NFKC; the surrounding spaces of codes; the spaces ``code_key`` removes).

The characters with the White_Space property in the Unicode Character Database
(``PropList.txt``, White_Space; 25 code points, unchanged since Unicode 6.3). The whole
list is kept, not only what can remain after NFKC (NFKC turns several of them into U+0020,
which changes nothing here). ``str.isspace`` is not used: it also takes U+001C to U+001F,
which are not White_Space."""

_SPACE_SET: Final = frozenset(WHITE_SPACE)
_SPACE_CLASS: Final = "[" + re.escape(WHITE_SPACE) + "]"
"""One K42 space, as a regular expression character class."""


def _prepare(text: str) -> str:
    """NFKC, then the K42 spaces around the text removed (5.4 for numbers; K40, K41)."""
    return unicodedata.normalize("NFKC", text).strip(WHITE_SPACE)


def is_blank(text: str) -> bool:
    """Whether ``text`` is empty or only K42 spaces (K43).

    No NFKC: it is applied only inside the number, date and business-number parsers. No
    character outside ``WHITE_SPACE`` turns into only spaces under NFKC, so the answer is the
    same as with it.
    """
    return text.strip(WHITE_SPACE) == ""


_NUMBER: Final = re.compile(r"(?P<int>[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.(?P<frac>[0-9]+))?")
"""K21. ``[0-9]`` is ASCII only (``\\d`` would take other scripts' digits)."""
_MAX_INT_DIGITS: Final = 15
_CURRENCY_PREFIXES: Final = ("₩", "\\")
_CURRENCY_SUFFIX: Final = "원"
_DIGIT_CHUNK: Final = 640
"""Digits converted per ``int()`` call: the lowest limit Python lets a process set on
converting a string to an integer (``sys.int_info.str_digits_check_threshold``, 640; the
default limit is 4,300). So the conversion works whatever the process sets."""


def _digits_to_int(digits: str) -> int:
    """The integer an ASCII digit string stands for, of any length.

    ``int()`` refuses strings over the interpreter's limit (4,300 digits by default) with
    ``ValueError``. Converting in chunks keeps every ``int()`` call short; the process-wide
    limit is not changed.
    """
    value = 0
    for start in range(0, len(digits), _DIGIT_CHUNK):
        chunk = digits[start : start + _DIGIT_CHUNK]
        value = value * 10 ** len(chunk) + int(chunk)
    return value


def parse_number(text: str) -> Fraction | None:
    """A number written as ``text``, or None when it is malformed (5.4, K21, K42).

    NFKC, then surrounding spaces removed, then one leading ``₩`` or ``\\`` (with the spaces
    after it) and one trailing ``원`` (with the spaces before it) removed. What is left must
    match ``([0-9]+|[0-9]{1,3}(,[0-9]{3})+)(\\.[0-9]+)?`` in full, with at most 15 digits
    before the decimal point (commas not counted, leading zeros counted). The decimal part
    may be of any length. Nothing else is repaired.
    """
    rest = _prepare(text)
    if rest.startswith(_CURRENCY_PREFIXES):
        rest = rest[1:].lstrip(WHITE_SPACE)
    if rest.endswith(_CURRENCY_SUFFIX):
        rest = rest[: -len(_CURRENCY_SUFFIX)].rstrip(WHITE_SPACE)
    match = _NUMBER.fullmatch(rest)
    if match is None:
        return None
    int_digits = match.group("int").replace(",", "")
    if len(int_digits) > _MAX_INT_DIGITS:
        return None
    frac_digits = (match.group("frac") or "").rstrip("0")
    scale = 10 ** len(frac_digits)
    return Fraction(int(int_digits) * scale + _digits_to_int(frac_digits), scale)


_DATE_FORMS: Final = (
    re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})"),
    re.compile(r"(?P<y>[0-9]{4})\.(?P<m>[0-9]{2})\.(?P<d>[0-9]{2})"),
    re.compile(r"(?P<y>[0-9]{4})/(?P<m>[0-9]{2})/(?P<d>[0-9]{2})"),
    re.compile(
        rf"(?P<y>[0-9]{{4}})\.{_SPACE_CLASS}?(?P<m>[0-9]{{1,2}})\.{_SPACE_CLASS}?(?P<d>[0-9]{{1,2}})\.?"
    ),
    re.compile(
        rf"(?P<y>[0-9]{{4}})년{_SPACE_CLASS}(?P<m>[0-9]{{1,2}})월{_SPACE_CLASS}(?P<d>[0-9]{{1,2}})일"
    ),
)
"""YYYY-MM-DD, YYYY.MM.DD, YYYY/MM/DD, YYYY. M. D., YYYY년 M월 D일 (K41: one space where
the form has one, none elsewhere)."""
_DATE_SHORT: Final = re.compile(r"(?P<y>[0-9]{2})\.(?P<m>[0-9]{2})\.(?P<d>[0-9]{2})")
"""YY.MM.DD, read as 20YY."""


def _make_date(year: int, month: str, day: str) -> date | None:
    try:
        return date(year, int(month), int(day))
    except ValueError:
        return None


def parse_date(text: str) -> date | None:
    """A date in one of the six forms of 5.4, or None (malformed, or a day that does not
    exist such as 2026-02-30).

    K41 (주 세션의 해석, 계약 반영 전): NFKC and the surrounding spaces removed first, as
    for numbers. Every group the forms capture has at most four ASCII digits.
    """
    prepared = _prepare(text)
    for form in _DATE_FORMS:
        match = form.fullmatch(prepared)
        if match is not None:
            return _make_date(int(match.group("y")), match.group("m"), match.group("d"))
    short = _DATE_SHORT.fullmatch(prepared)
    if short is not None:
        return _make_date(2000 + int(short.group("y")), short.group("m"), short.group("d"))
    return None


_ASCII_DIGITS: Final = frozenset("0123456789")
_BIZ_NO_SEPARATORS: Final = frozenset("-" + WHITE_SPACE)
_BIZ_NO_LENGTH: Final = 10


def normalize_biz_no(text: str) -> str | None:
    """A business registration number as ten ASCII digits, or None (5.4).

    K40 (주 세션의 해석, 계약 반영 전): NFKC and the surrounding spaces removed; then only
    ASCII digits, hyphen-minus and K42 spaces may remain, with exactly ten digits. Any other
    character (a letter, a point, another dash) makes it malformed.
    """
    digits: list[str] = []
    for char in _prepare(text):
        if char in _ASCII_DIGITS:
            digits.append(char)
        elif char not in _BIZ_NO_SEPARATORS:
            return None
    if len(digits) != _BIZ_NO_LENGTH:
        return None
    return "".join(digits)


def code_key(code: str) -> str:
    """The candidate key of an item code: upper case, without spaces (K42) and hyphens (5.4).

    Only for finding candidates (R5, K33). It is applied the same way to the document's
    item code and to every item code in the master data, including partner codes. Equal
    keys do not mean the same item; the rules compare the code itself.
    """
    return "".join(char for char in code.upper() if char != "-" and char not in _SPACE_SET)


def _parse(kind: FieldKind, text: str, unit_aliases: Mapping[str, str]) -> NormalValue | None:
    """The normalized value of ``text`` for a field of ``kind``, or None if malformed.

    K43 (주 세션의 해석, 계약 반영 전): a blank value is malformed for every kind.
    """
    if is_blank(text):
        return None
    match kind:
        case FieldKind.NUMBER:
            return parse_number(text)
        case FieldKind.DATE:
            return parse_date(text)
        case FieldKind.BIZ_NO:
            return normalize_biz_no(text)
        case FieldKind.UNIT:
            return UnitValue(raw=text, unit=unit_aliases.get(text))
        case FieldKind.ITEM_CODE:
            code = text.strip(WHITE_SPACE)  # K42: no NFKC for codes
            return CodeValue(code=code, key=code_key(code))
        case FieldKind.PO_NUMBER | FieldKind.DOC_NUMBER:
            return text.strip(WHITE_SPACE)  # K42
        case FieldKind.TEXT:
            return text
        case _:
            assert_never(kind)


def _checks_evidence(kind: FieldKind) -> bool:
    """5.4: the evidence is checked for the model's numbers and dates only."""
    match kind:
        case FieldKind.NUMBER | FieldKind.DATE:
            return True
        case (
            FieldKind.BIZ_NO
            | FieldKind.UNIT
            | FieldKind.ITEM_CODE
            | FieldKind.PO_NUMBER
            | FieldKind.DOC_NUMBER
            | FieldKind.TEXT
        ):
            return False
        case _:
            assert_never(kind)


def _model_verdict(
    kind: FieldKind, field: Field, unit_aliases: Mapping[str, str]
) -> tuple[Verdict, NormalValue | None]:
    match field.status:
        case FieldStatus.ABSENT:
            return Verdict.ABSENT, None
        case FieldStatus.UNREADABLE:
            return Verdict.UNREADABLE, None
        case FieldStatus.READ:
            if field.value is None:
                return Verdict.MALFORMED, None
            value = _parse(kind, field.value, unit_aliases)
            if value is None:
                return Verdict.MALFORMED, None
            if _checks_evidence(kind):
                evidence = (
                    None
                    if field.evidence_text is None
                    else _parse(kind, field.evidence_text, unit_aliases)
                )
                if evidence is None or evidence != value:
                    return Verdict.EVIDENCE_MISMATCH, None
            return Verdict.READ, value
        case _:
            assert_never(field.status)


def _normalize_field(
    name: str,
    line_id: str | None,
    model_field: Field,
    edit: str | None,
    unit_aliases: Mapping[str, str],
) -> NormalizedField:
    kind = FIELD_KINDS[name]
    if edit is None:
        verdict, value = _model_verdict(kind, model_field, unit_aliases)
        source = Source.MODEL
    else:
        # 5.4: an edited field is read when its form fits, whatever the model said; the
        # evidence is not looked at.
        value = _parse(kind, edit, unit_aliases)
        verdict = Verdict.MALFORMED if value is None else Verdict.READ
        source = Source.HUMAN
    return NormalizedField(
        name=name,
        line_id=line_id,
        kind=kind,
        source=source,
        model_field=model_field,
        edit=edit,
        verdict=verdict,
        value=value,
    )


def _parse_path(path: str, line_ids: set[str]) -> FieldPath:
    try:
        parsed = parse_field_path(path)
    except ValueError as error:
        raise EditPathError(str(error)) from error
    # The contract's parser matches with ``$``, which also matches before a final newline
    # ("header.po_number\n"). Only the exact written form is a path.
    if str(parsed) != path:
        raise EditPathError(f"field path must be exactly {str(parsed)!r}: {path!r}")
    if parsed.line_id is not None and parsed.line_id not in line_ids:
        raise EditPathError(f"no line {parsed.line_id} for path {path!r}")
    return parsed


def _normalize_line(
    line: Line, edits: Mapping[FieldPath, str], unit_aliases: Mapping[str, str]
) -> NormalizedLine:
    def build(name: str, field: Field) -> NormalizedField:
        edit = edits.get(FieldPath(field=name, line_id=line.line_id))
        return _normalize_field(name, line.line_id, field, edit, unit_aliases)

    return NormalizedLine(
        line_id=line.line_id,
        page=line.page,
        item_code=build("item_code", line.item_code),
        item_name=build("item_name", line.item_name),
        spec=build("spec", line.spec),
        unit=build("unit", line.unit),
        qty=build("qty", line.qty),
        unit_price=build("unit_price", line.unit_price),
        amount=build("amount", line.amount),
        note=build("note", line.note),
    )


def normalize(
    result: ExtractionResult, edits: Sequence[FieldEdit], unit_aliases: Mapping[str, str]
) -> NormalizedDoc:
    """Normalize an extraction result with the human edits (RULES.md 5.4).

    ``edits`` is in the order written; for one path the last edit is the one in use.
    ``unit_aliases`` maps a written unit to a unit (``UnitAlias``). Every edit path is
    checked first: one that is not ``header.<field>`` or ``line:<line_id>.<field>``, or
    names a field or line that does not exist, raises ``EditPathError``.
    """
    line_ids = {line.line_id for line in result.lines}
    in_use: dict[FieldPath, str] = {}
    for edit in edits:
        in_use[_parse_path(edit.path, line_ids)] = edit.value

    def build(name: str, field: Field) -> NormalizedField:
        edit = in_use.get(FieldPath(field=name, line_id=None))
        return _normalize_field(name, None, field, edit, unit_aliases)

    head = result.header
    header = NormalizedHeader(
        doc_number=build("doc_number", head.doc_number),
        issue_date=build("issue_date", head.issue_date),
        supplier_name=build("supplier_name", head.supplier_name),
        supplier_biz_no=build("supplier_biz_no", head.supplier_biz_no),
        buyer_name=build("buyer_name", head.buyer_name),
        buyer_biz_no=build("buyer_biz_no", head.buyer_biz_no),
        po_number=build("po_number", head.po_number),
        due_date=build("due_date", head.due_date),
        delivery_place=build("delivery_place", head.delivery_place),
        supply_amount=build("supply_amount", head.supply_amount),
        tax_amount=build("tax_amount", head.tax_amount),
        total_amount=build("total_amount", head.total_amount),
    )
    lines = tuple(_normalize_line(line, in_use, unit_aliases) for line in result.lines)
    return NormalizedDoc(doc_type=result.doc_type, header=header, lines=lines)
