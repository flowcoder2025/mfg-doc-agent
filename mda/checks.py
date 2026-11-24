"""Arithmetic checks on a normalized document (RULES.md 5.5).

``checks(doc)`` gives C1 for every line (in line order), then C2, C3 and C4 (K33), in the
contract's shape (``CheckEntry``). Each result is pass, fail or na. Only the formulas and
na conditions of the 5.5 table decide (K16); the per-form table there is for looking up.
Arithmetic is ``int`` and ``Fraction`` only, and the comparison is exact.

"읽지 못함" is ``NormalizedField.is_not_read``: absent, unreadable, malformed or evidence
mismatch. A value a person fixed from unreadable is read, and the checks use it (K4).

The checks do not know the route. When reconciliation decides the route is not_target,
it leaves the checks out (K26).

The module is pure, like ``mda/normalize.py``.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Final

from mdcontract.enums import CheckId, CheckResult, Scope
from mdcontract.reconcile_result import CheckEntry

from mda.normalize import NormalizedDoc, NormalizedHeader, NormalizedLine, Verdict

__all__ = ["TAX_RATE", "c2_target", "checks"]

TAX_RATE: Final = Fraction(1, 10)
"""Tax is the supply amount times this, fractions of a won dropped (RULES.md 1)."""


def _compare(left: Fraction | None, right: Fraction | None) -> CheckResult:
    if left is None or right is None:
        return CheckResult.NA
    return CheckResult.PASS if left == right else CheckResult.FAIL


def _c1(line: NormalizedLine) -> CheckResult:
    """qty x unit_price = amount; na when any of the three is "읽지 못함"."""
    qty = line.qty.as_number()
    unit_price = line.unit_price.as_number()
    product = None if qty is None or unit_price is None else qty * unit_price
    return _compare(product, line.amount.as_number())


def c2_target(header: NormalizedHeader) -> Fraction | None:
    """The value C2 compares the sum of line amounts with, or None (not determined).

    supply_amount if it was read. Otherwise total_amount if it was read and supply_amount
    and tax_amount are both absent. Otherwise not determined (5.5).
    """
    supply = header.supply_amount.as_number()
    if supply is not None:
        return supply
    if (
        header.supply_amount.verdict is Verdict.ABSENT
        and header.tax_amount.verdict is Verdict.ABSENT
    ):
        return header.total_amount.as_number()
    return None


def _c2(doc: NormalizedDoc) -> CheckResult:
    """Sum of line amounts = target; na when a line amount is "읽지 못함" or there is no
    target."""
    amounts = [line.amount.as_number() for line in doc.lines]
    total = Fraction(0)
    for amount in amounts:
        if amount is None:
            return CheckResult.NA
        total += amount
    return _compare(total, c2_target(doc.header))


def _c3(header: NormalizedHeader) -> CheckResult:
    """tax_amount = floor(supply_amount x 1/10); na when either is "읽지 못함"."""
    supply = header.supply_amount.as_number()
    tax_due = None if supply is None else Fraction(math.floor(supply * TAX_RATE))
    return _compare(header.tax_amount.as_number(), tax_due)


def _c4(header: NormalizedHeader) -> CheckResult:
    """supply_amount + tax_amount = total_amount; na when any of the three is "읽지 못함"."""
    supply = header.supply_amount.as_number()
    tax = header.tax_amount.as_number()
    added = None if supply is None or tax is None else supply + tax
    return _compare(added, header.total_amount.as_number())


def checks(doc: NormalizedDoc) -> list[CheckEntry]:
    """C1 for each line in document order, then C2, C3, C4 (RULES.md 5.5, K33)."""
    entries = [
        CheckEntry(check=CheckId.C1, scope=Scope.LINE, line_id=line.line_id, result=_c1(line))
        for line in doc.lines
    ]
    entries.append(CheckEntry(check=CheckId.C2, scope=Scope.DOC, line_id=None, result=_c2(doc)))
    entries.append(
        CheckEntry(check=CheckId.C3, scope=Scope.DOC, line_id=None, result=_c3(doc.header))
    )
    entries.append(
        CheckEntry(check=CheckId.C4, scope=Scope.DOC, line_id=None, result=_c4(doc.header))
    )
    return entries
