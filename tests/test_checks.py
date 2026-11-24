"""Arithmetic checks (RULES.md 5.5, K16, K33): T-CHK 1 to 3.

T-CHK 4 (the per-form table against the development documents) is measured by the
coordinating session in WI-010. Every expected result below is worked out by hand from the
5.5 formulas and na conditions.
"""

from collections.abc import Sequence
from fractions import Fraction

import pytest
from mdcontract.enums import CheckId, CheckResult, DocType, Scope
from mdcontract.extraction import Field, Header, Line
from mdcontract.reconcile_result import CheckEntry

from mda.checks import TAX_RATE, c2_target, checks
from mda.normalize import FieldEdit, normalize
from tests.extraction_builders import (
    UNIT_ALIASES,
    absent,
    extraction,
    header,
    line,
    read,
    read_ev,
    unreadable,
)

PASS, FAIL, NA = CheckResult.PASS, CheckResult.FAIL, CheckResult.NA


def _run(
    head: Header | None = None,
    lines: list[Line] | None = None,
    edits: Sequence[tuple[str, str]] = (),
    doc_type: DocType = DocType.DELIVERY_NOTE,
) -> list[CheckEntry]:
    doc = normalize(
        extraction(head, lines, doc_type),
        [FieldEdit(path, value) for path, value in edits],
        UNIT_ALIASES,
    )
    return checks(doc)


def _results(entries: list[CheckEntry]) -> dict[str, CheckResult]:
    """``C1:p1-1`` for line checks, ``C2`` and so on for document checks."""
    out: dict[str, CheckResult] = {}
    for entry in entries:
        key = entry.check.value if entry.line_id is None else f"{entry.check.value}:{entry.line_id}"
        out[key] = entry.result
    return out


def _num(value: str) -> Field:
    """A read number whose evidence is the same text."""
    return read(value)


# --- T-CHK 1: pass, fail and na of each check ------------------------------------------------


def test_t_chk_1_consistent_document_passes_everything() -> None:
    assert _results(_run()) == {"C1:p1-1": PASS, "C2": PASS, "C3": PASS, "C4": PASS}


C1_CASES = [
    # (qty, unit_price, amount, C1)
    (_num("60"), _num("1000"), _num("60000"), PASS),
    (_num("60"), _num("1000"), _num("60001"), FAIL),
    (_num("60"), _num("1000"), _num("59999"), FAIL),
    (unreadable(), _num("1000"), _num("60000"), NA),
    (_num("60"), absent(), _num("60000"), NA),
    (_num("60"), _num("1000"), read("60,00"), NA),  # malformed
    (read_ev("60", "50"), _num("1000"), _num("60000"), NA),  # evidence mismatch
    (_num("60"), unreadable(), unreadable(), NA),
    # exact arithmetic on decimals
    (_num("2.5"), read_ev("1000", "1,000"), read_ev("2500", "2,500"), PASS),
    (_num("0.1"), _num("3"), _num("0.3"), PASS),
    (_num("0.1"), _num("3"), _num("0.30000000000000004"), FAIL),
    (_num("3"), _num("333.33"), _num("999.99"), PASS),
    (_num("0"), _num("1000"), _num("0"), PASS),
    (_num("12.50"), _num("2"), _num("25"), PASS),
]


@pytest.mark.parametrize(("qty", "unit_price", "amount", "result"), C1_CASES)
def test_t_chk_1_c1(qty: Field, unit_price: Field, amount: Field, result: CheckResult) -> None:
    lines = [line(qty=qty, unit_price=unit_price, amount=amount)]
    assert _results(_run(lines=lines))["C1:p1-1"] is result


def test_t_chk_1_c2_pass_fail_na() -> None:
    two = [line(1, 1, amount=_num("10000")), line(1, 2, amount=_num("50000"))]
    assert _results(_run(lines=two))["C2"] is PASS  # 10,000 + 50,000 = 60,000
    off = [line(1, 1, amount=_num("10000")), line(1, 2, amount=_num("50001"))]
    assert _results(_run(lines=off))["C2"] is FAIL
    masked = [line(1, 1, amount=_num("10000")), line(1, 2, amount=unreadable())]
    assert _results(_run(lines=masked))["C2"] is NA
    absent_amount = [line(1, 1, amount=_num("60000")), line(1, 2, amount=absent())]
    assert _results(_run(lines=absent_amount))["C2"] is NA


C3_C4_CASES = [
    # (supply_amount, tax_amount, total_amount, C3, C4)
    (_num("60000"), _num("6000"), _num("66000"), PASS, PASS),
    (_num("60000"), _num("6001"), _num("66001"), FAIL, PASS),
    (_num("60000"), _num("6000"), _num("66001"), PASS, FAIL),
    (_num("60000"), unreadable(), _num("66000"), NA, NA),
    (absent(), _num("6000"), _num("66000"), NA, NA),
    (_num("60000"), _num("6000"), absent(), PASS, NA),
    (_num("60000"), absent(), _num("66000"), NA, NA),
    # K21 reads "6.000" as the number 6 (the point is a decimal point), and its evidence
    # agrees, so tax is 6: 6 is not floor(6,000) and 60,000 + 6 is not 66,000
    (_num("60000"), read("6.000"), _num("66000"), FAIL, FAIL),
    (_num("60000"), read_ev("6000", "6,001"), _num("66000"), NA, NA),  # evidence mismatch
]


@pytest.mark.parametrize(("supply", "tax", "total", "c3", "c4"), C3_C4_CASES)
def test_t_chk_1_c3_c4(
    supply: Field, tax: Field, total: Field, c3: CheckResult, c4: CheckResult
) -> None:
    head = header(supply_amount=supply, tax_amount=tax, total_amount=total)
    results = _results(_run(head))
    assert results["C3"] is c3
    assert results["C4"] is c4


# --- T-CHK 2: what C2 compares with -----------------------------------------------------------

C2_TARGETS = [
    # (supply_amount, tax_amount, total_amount, target, C2 with lines summing to 60,000)
    # supply amount read: it is the target, even when the total differs
    (_num("60000"), _num("6000"), _num("66000"), Fraction(60000), PASS),
    (_num("60001"), _num("6000"), _num("66001"), Fraction(60001), FAIL),
    # only a total: supply and tax both absent
    (absent(), absent(), _num("60000"), Fraction(60000), PASS),
    (absent(), absent(), _num("66000"), Fraction(66000), FAIL),
    # no total line at all
    (absent(), absent(), absent(), None, NA),
    # supply amount masked
    (unreadable(), _num("6000"), _num("66000"), None, NA),
    (unreadable(), absent(), _num("60000"), None, NA),
    # the total is used only when supply and tax are both absent
    (absent(), _num("6000"), _num("60000"), None, NA),
    (absent(), unreadable(), _num("60000"), None, NA),
    (read("60.000.0"), absent(), _num("60000"), None, NA),  # malformed is not absent
    (read_ev("60000", "6,000"), absent(), _num("60000"), None, NA),  # evidence mismatch
    (absent(), absent(), unreadable(), None, NA),
]


@pytest.mark.parametrize(("supply", "tax", "total", "target", "c2"), C2_TARGETS)
def test_t_chk_2_c2_target(
    supply: Field, tax: Field, total: Field, target: Fraction | None, c2: CheckResult
) -> None:
    head = header(supply_amount=supply, tax_amount=tax, total_amount=total)
    doc = normalize(extraction(head), [], UNIT_ALIASES)
    assert c2_target(doc.header) == target
    assert _results(checks(doc))["C2"] is c2


def test_t_chk_2_only_a_total_runs_c2_but_not_c3_c4() -> None:
    # 5.5 per-form table, "L2, 합계금액 하나": C1, C2 (target the total), no C3 and C4
    head = header(supply_amount=absent(), tax_amount=absent(), total_amount=_num("60000"))
    assert _results(_run(head)) == {"C1:p1-1": PASS, "C2": PASS, "C3": NA, "C4": NA}


def test_t_chk_2_edits_decide_the_target() -> None:
    # supply absent but filled in by a person: read, so it is the target
    head = header(supply_amount=absent(), tax_amount=absent(), total_amount=_num("66000"))
    edited = _run(head, edits=[("header.supply_amount", "60,000")])
    assert _results(edited)["C2"] is PASS
    # a masked total filled in by a person (supply and tax absent): the total is the target
    head = header(supply_amount=absent(), tax_amount=absent(), total_amount=unreadable())
    assert _results(_run(head))["C2"] is NA
    assert _results(_run(head, edits=[("header.total_amount", "60000")]))["C2"] is PASS


# --- T-CHK 3: tax is 10 percent of the supply amount, fractions of a won dropped -------------

TAX_CASES = [
    # (supply_amount, tax_amount, C3)
    ("60000", "6000", PASS),
    ("12345", "1234", PASS),  # 1,234.5 -> 1,234
    ("12345", "1235", FAIL),  # not rounded up
    ("19", "1", PASS),  # 1.9 -> 1
    ("19", "2", FAIL),
    ("9", "0", PASS),  # 0.9 -> 0
    ("10", "1", PASS),
    ("60961", "6096", PASS),  # 6,096.1 -> 6,096
    ("60969", "6096", PASS),  # 6,096.9 -> 6,096
    ("60969", "6097", FAIL),
    ("60960", "6096", PASS),
    ("12.5", "1", PASS),  # 1.25 -> 1
    ("999999999999999", "99999999999999", PASS),  # 99,999,999,999,999.9 -> ...999
    ("0", "0", PASS),
]


@pytest.mark.parametrize(("supply", "tax", "result"), TAX_CASES)
def test_t_chk_3_tax_drops_fractions(supply: str, tax: str, result: CheckResult) -> None:
    head = header(supply_amount=_num(supply), tax_amount=_num(tax))
    assert _results(_run(head))["C3"] is result


def test_tax_rate_is_exact() -> None:
    assert Fraction(1, 10) == TAX_RATE


# --- K33: the order and shape of the entries --------------------------------------------------


def test_k33_c1_by_line_then_c2_c3_c4() -> None:
    lines = [
        line(1, 1, qty=_num("20"), amount=_num("20000")),  # 20 x 1,000 = 20,000
        line(1, 2, qty=unreadable(), amount=_num("10000")),  # qty masked
        line(2, 1, qty=_num("20"), amount=_num("30000")),  # 20 x 1,000 is not 30,000
    ]
    entries = _run(lines=lines)
    assert [(e.check, e.scope, e.line_id) for e in entries] == [
        (CheckId.C1, Scope.LINE, "p1-1"),
        (CheckId.C1, Scope.LINE, "p1-2"),
        (CheckId.C1, Scope.LINE, "p2-1"),
        (CheckId.C2, Scope.DOC, None),
        (CheckId.C3, Scope.DOC, None),
        (CheckId.C4, Scope.DOC, None),
    ]
    # 20,000 + 10,000 + 30,000 = 60,000, the supply amount
    assert [e.result for e in entries] == [PASS, NA, FAIL, PASS, PASS, PASS]


def test_no_lines_sum_to_zero() -> None:
    # 5.5 read literally: the sum of no line amounts is 0 (the summary blocks such a document)
    entries = _run(lines=[])
    assert [e.check for e in entries] == [CheckId.C2, CheckId.C3, CheckId.C4]
    assert _results(entries)["C2"] is FAIL  # 0 is not 60,000
    zero = header(supply_amount=_num("0"), tax_amount=_num("0"), total_amount=_num("0"))
    assert _results(_run(zero, lines=[])) == {"C2": PASS, "C3": PASS, "C4": PASS}


def test_checks_do_not_depend_on_doc_type() -> None:
    # the route is reconciliation's (K26); the checks compute the same
    assert _results(_run(doc_type=DocType.PURCHASE_ORDER)) == _results(_run())


# --- the masked contract example and T-NORM 6 seen from the checks ---------------------------


def test_masked_example() -> None:
    # vendor/contract/examples/example_extraction_masked.yaml: po_number and the line's
    # unit_price covered; qty 60, amount 60,000, supply 60,000, tax 6,000, total 66,000
    head = header(po_number=unreadable())
    lines = [line(unit_price=unreadable())]
    assert _results(_run(head, lines)) == {"C1:p1-1": NA, "C2": PASS, "C3": PASS, "C4": PASS}


def test_fixed_values_are_checked() -> None:
    # K4: a value a person filled in for a masked qty is used by the checks
    lines = [line(qty=unreadable())]
    assert _results(_run(lines=lines))["C1:p1-1"] is NA
    assert _results(_run(lines=lines, edits=[("line:p1-1.qty", "60")]))["C1:p1-1"] is PASS
    assert _results(_run(lines=lines, edits=[("line:p1-1.qty", "61")]))["C1:p1-1"] is FAIL
    # an evidence mismatch on a line amount makes C1 and C2 na; fixing it brings them back
    mismatch = [line(amount=read_ev("60000", "6,000"))]
    assert _results(_run(lines=mismatch)) == {"C1:p1-1": NA, "C2": NA, "C3": PASS, "C4": PASS}
    fixed = _run(lines=mismatch, edits=[("line:p1-1.amount", "60,000")])
    assert _results(fixed) == {"C1:p1-1": PASS, "C2": PASS, "C3": PASS, "C4": PASS}
