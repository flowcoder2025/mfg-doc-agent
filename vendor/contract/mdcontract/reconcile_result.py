"""Reconciliation result shape (RULES.md 5.7).

The top-level keys are the plan's: ``route``, ``header_rules``, ``line_rules``,
``checks``, ``links``, ``invalid_choices``, ``summary``, ``input_hashes``,
``digest``. Quantities in ``links`` and in ``RuleDetail`` are in the item's
base unit, written as decimal text.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from pydantic import BaseModel, ConfigDict, model_validator

from ._types import DecimalText, IntText, LineId, PoLineRef, Sha256Hex
from .enums import (
    DOC_CHECKS,
    DOC_RULES,
    HUMAN_BASIS_RULES,
    INBOUND_RULES,
    LINE_CHECKS,
    LINE_RULES,
    OUTBOUND_RULES,
    Basis,
    BlockingCode,
    CheckId,
    CheckResult,
    ChoiceKind,
    ReviewCode,
    Route,
    RuleId,
    RuleResult,
    Scope,
    SummaryState,
)

_STRICT = ConfigDict(extra="forbid", frozen=True)

_RULE_ORDER = {rule: index for index, rule in enumerate(RuleId)}
_CHECK_ORDER = {check: index for index, check in enumerate(CheckId)}
_BLOCKING_ORDER = {code: index for index, code in enumerate(BlockingCode)}
_REVIEW_ORDER = {code: index for index, code in enumerate(ReviewCode)}
_KIND_ORDER = {kind: index for index, kind in enumerate(ChoiceKind)}


def line_key(line_id: str | None) -> tuple[int, int]:
    """Document order of a line id (``p{page}-{n}``). ``None`` (document level) sorts first."""
    if line_id is None:
        return (0, 0)
    page, index = line_id[1:].split("-")
    return (int(page), int(index))


_RULE_CONDITIONS: dict[BlockingCode | ReviewCode, frozenset[RuleId] | None] = {
    BlockingCode.HUMAN_UNRESOLVED: frozenset(
        {RuleId.R3, RuleId.R5, RuleId.R6, RuleId.R7, RuleId.S5, RuleId.S7}
    ),
    BlockingCode.PO_NOT_MATCHED: frozenset({RuleId.R3}),
    BlockingCode.LINE_NOT_LINKED: frozenset({RuleId.R6}),
    BlockingCode.CUSTOMER_NOT_MATCHED: frozenset({RuleId.S2}),
    ReviewCode.MISMATCH: None,
    ReviewCode.HUMAN: frozenset({RuleId.R8, RuleId.R10, RuleId.S9, RuleId.S10}),
}
"""Conditions that come from rule results, with the rules they can name (None: any).
Every other condition has ``rule: null`` (K33)."""

_LINE_CONDITIONS = frozenset(
    {
        BlockingCode.CONFIRMED_QTY_EMPTY,
        BlockingCode.QTY_UNREADABLE_OR_ZERO,
        ReviewCode.CONFIRMED_QTY_DIFFERS,
    }
)
_DOC_CONDITIONS = frozenset({BlockingCode.NOT_TARGET, BlockingCode.NO_LINES})


def reason_problem(
    code: BlockingCode | ReviewCode, rule: RuleId | None, line_id: str | None
) -> str | None:
    """K33: ``rule`` only for conditions from rule results; ``line_id`` where the condition is
    about a line (a rule condition names a line exactly for a line-scope rule)."""
    if code in _RULE_CONDITIONS:
        allowed = _RULE_CONDITIONS[code]
        if rule is None:
            return f"{code.value} comes from a rule result and names the rule (K33)"
        if allowed is not None and rule not in allowed:
            return f"{code.value} cannot name rule {rule.value}"
        if (rule in LINE_RULES) != (line_id is not None):
            return f"{code.value} for {rule.value} names a line exactly for a line-scope rule"
        return None
    if rule is not None:
        return f"{code.value} is not a rule-result condition; rule is null (K33)"
    if code in _LINE_CONDITIONS and line_id is None:
        return f"{code.value} names a line"
    if code in _DOC_CONDITIONS and line_id is not None:
        return f"{code.value} is a document-level condition"
    return None


def reason_key(condition: int, rule: RuleId | None, line_id: str | None) -> tuple[int, ...]:
    """K33: condition order, document level first, then line order, then rule number."""
    rule_rank = -1 if rule is None else _RULE_ORDER[rule]
    return (condition, 0 if line_id is None else 1, *line_key(line_id), rule_rank)


def basis_problem(rule: RuleId, result: RuleResult, basis: Basis) -> str | None:
    """K13: ``basis: human`` only comes from a ``MATCH(human)`` row."""
    if basis is Basis.HUMAN and (result is not RuleResult.MATCH or rule not in HUMAN_BASIS_RULES):
        return f"{rule.value} {result.value} cannot have basis human (K13)"
    return None


def route_rule_problems(route: Route, rules: list[RuleId]) -> list[str]:
    """K26 and 5.6: not_target runs no rule; inbound runs R rules; outbound runs S rules."""
    allowed: frozenset[RuleId] = frozenset()
    if route is Route.INBOUND:
        allowed = frozenset(INBOUND_RULES)
    elif route is Route.OUTBOUND:
        allowed = frozenset(OUTBOUND_RULES)
    return [
        f"route {route.value} has no rule {rule.value}" for rule in rules if rule not in allowed
    ]


def _out_of_order(keys: Sequence[tuple[int, ...]]) -> bool:
    return any(a > b for a, b in pairwise(keys))


class Rational(BaseModel):
    """A rational number as numerator and denominator (both integer text, den > 0)."""

    model_config = _STRICT

    num: IntText
    den: IntText

    @model_validator(mode="after")
    def _den_positive(self) -> Rational:
        # As text: ``IntText`` writes zero only as "0", and ``int()`` has a digit limit.
        if self.den == "0":
            raise ValueError("den must be positive")
        return self


class RuleDetail(BaseModel):
    """What a rule found. Every key is optional; a rule fills the keys that apply to it.

    * ``candidates``: R3 HUMAN (PO numbers, in the order of the candidate rule),
      R5/S5 HUMAN (our item codes, in candidate order).
    * ``po``: R3 MATCH, the purchase order found or chosen.
    * ``item``: R5/S5 MATCH, our item code.
    * ``po_line``: R6, the purchase order line the line is linked to.
    * ``unit``: R7/S7 MATCH, the unit used.
    * ``converted``: R7 MATCH, true when the unit differs from the PO line's unit (환산함).
    * ``partial``: R8 MATCH with q < R (부분 납품).
    * ``remaining_before``: R8, max(R, 0). ``remaining_after``: R8, max(R - q, 0).
      ``excess``: R8, max(q - R, 0). All based on q, not on the confirmed quantity.
    * ``unit_price_base``, ``ref_unit_price_base``: R9/S9, unit price per base unit of the
      document and of the reference (PO line or price list).
    """

    model_config = _STRICT

    candidates: list[str] | None = None
    po: str | None = None
    item: str | None = None
    po_line: PoLineRef | None = None
    unit: str | None = None
    converted: bool | None = None
    partial: bool | None = None
    remaining_before: DecimalText | None = None
    remaining_after: DecimalText | None = None
    excess: DecimalText | None = None
    unit_price_base: Rational | None = None
    ref_unit_price_base: Rational | None = None


class HeaderRule(BaseModel):
    """Result of a document-scope rule."""

    model_config = _STRICT

    rule: RuleId
    result: RuleResult
    basis: Basis
    detail: RuleDetail

    @model_validator(mode="after")
    def _scope(self) -> HeaderRule:
        if self.rule not in DOC_RULES:
            raise ValueError(f"{self.rule.value} is not a document-scope rule")
        problem = basis_problem(self.rule, self.result, self.basis)
        if problem is not None:
            raise ValueError(problem)
        return self


class LineRule(BaseModel):
    """Result of a line-scope rule for one line."""

    model_config = _STRICT

    line_id: LineId
    rule: RuleId
    result: RuleResult
    basis: Basis
    detail: RuleDetail

    @model_validator(mode="after")
    def _scope(self) -> LineRule:
        if self.rule not in LINE_RULES:
            raise ValueError(f"{self.rule.value} is not a line-scope rule")
        problem = basis_problem(self.rule, self.result, self.basis)
        if problem is not None:
            raise ValueError(problem)
        if self.rule is RuleId.R8:
            values = (
                self.detail.remaining_before,
                self.detail.remaining_after,
                self.detail.excess,
            )
            if self.result is RuleResult.NA and any(v is not None for v in values):
                raise ValueError("R8 NA has null remaining_before, remaining_after, excess (K11)")
            if self.result is not RuleResult.NA and any(v is None for v in values):
                raise ValueError("R8 other than NA has remaining_before, remaining_after, excess")
        return self


class CheckEntry(BaseModel):
    """Result of one check. C1 has ``scope: line`` and a ``line_id``; C2-C4 ``scope: doc``."""

    model_config = _STRICT

    check: CheckId
    scope: Scope
    line_id: LineId | None
    result: CheckResult

    @model_validator(mode="after")
    def _scope(self) -> CheckEntry:
        if self.check in LINE_CHECKS:
            if self.scope is not Scope.LINE or self.line_id is None:
                raise ValueError(f"{self.check.value} needs scope line and a line_id")
        elif self.check in DOC_CHECKS and (self.scope is not Scope.DOC or self.line_id is not None):
            raise ValueError(f"{self.check.value} needs scope doc and no line_id")
        return self


class Link(BaseModel):
    """An inbound line whose R6 and R7 are MATCH, and what approval would allocate.

    ``confirmed_qty`` is in the document line's unit (null when empty).
    ``qty_base`` is the confirmed quantity in base units (null when empty).
    ``remaining_before`` is max(R, 0).
    """

    model_config = _STRICT

    line_id: LineId
    po_line: PoLineRef
    confirmed_qty: DecimalText | None
    qty_base: DecimalText | None
    remaining_before: DecimalText


class InvalidChoice(BaseModel):
    """A last choice for its (kind, target) that is not valid now (무효가 된 선택)."""

    model_config = _STRICT

    kind: ChoiceKind
    target: str
    value: str


class BlockingReason(BaseModel):
    """Why a document is ``blocked``: one item per (condition, rule, line) (K33).

    ``rule`` is set for conditions about a rule, ``line_id`` for conditions about a line;
    both are null for a document-level condition without a rule.
    """

    model_config = _STRICT

    code: BlockingCode
    rule: RuleId | None = None
    line_id: LineId | None = None


class ReviewReason(BaseModel):
    """Why a document ``needs_review``: one item per (condition, rule, line) (K33).

    Several "확인 필요" fields on one line, or several failed document checks, are one item.
    """

    model_config = _STRICT

    code: ReviewCode
    rule: RuleId | None = None
    line_id: LineId | None = None


class Summary(BaseModel):
    model_config = _STRICT

    state: SummaryState
    blocking: list[BlockingReason]
    review_reasons: list[ReviewReason]

    @model_validator(mode="after")
    def _consistent(self) -> Summary:
        items: list[tuple[BlockingCode | ReviewCode, RuleId | None, str | None]] = [
            (b.code, b.rule, b.line_id) for b in self.blocking
        ] + [(r.code, r.rule, r.line_id) for r in self.review_reasons]
        for code, rule, line_id in items:
            problem = reason_problem(code, rule, line_id)
            if problem is not None:
                raise ValueError(problem)
        if self.state is SummaryState.BLOCKED and not self.blocking:
            raise ValueError("blocked needs at least one blocking reason")
        if self.state is not SummaryState.BLOCKED and self.blocking:
            raise ValueError("only a blocked summary has blocking reasons")
        if self.state is SummaryState.BLOCKED and self.review_reasons:
            raise ValueError("a blocked summary has no review reasons (K12)")
        if self.state is SummaryState.NEEDS_REVIEW and not self.review_reasons:
            raise ValueError("needs_review needs at least one review reason")
        if self.state is SummaryState.CLEAN and self.review_reasons:
            raise ValueError("a clean summary has no review reasons")
        return self


class InputHashes(BaseModel):
    """SHA-256 of the content of each ``reconcile`` input (RULES.md 5.6 signature)."""

    model_config = _STRICT

    ctx: Sha256Hex
    doc: Sha256Hex
    choices: Sha256Hex
    confirmed: Sha256Hex
    master: Sha256Hex
    rules: Sha256Hex
    ledger: Sha256Hex
    prior: Sha256Hex


class ReconcileResult(BaseModel):
    """Output of ``reconcile`` for one document."""

    model_config = _STRICT

    route: Route
    header_rules: list[HeaderRule]
    line_rules: list[LineRule]
    checks: list[CheckEntry]
    links: list[Link]
    invalid_choices: list[InvalidChoice]
    summary: Summary
    input_hashes: InputHashes
    digest: Sha256Hex

    @model_validator(mode="after")
    def _consistent(self) -> ReconcileResult:
        problems = route_rule_problems(
            self.route, [r.rule for r in self.header_rules] + [r.rule for r in self.line_rules]
        )
        not_target_reason = any(b.code is BlockingCode.NOT_TARGET for b in self.summary.blocking)
        if self.route is Route.NOT_TARGET:
            if self.checks or self.links:
                problems.append("route not_target has no checks and no links (K26)")
            only_not_target = [b.code for b in self.summary.blocking] == [BlockingCode.NOT_TARGET]
            if self.summary.state is not SummaryState.BLOCKED or not only_not_target:
                problems.append("route not_target is blocked with the one reason not_target (K26)")
        elif not_target_reason:
            problems.append("blocking reason not_target needs route not_target")
        if self.route is not Route.INBOUND and self.links:
            problems.append("only an inbound result has links")
        problems.extend(self._order_problems())
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def _order_problems(self) -> list[str]:
        """K33: the order of every list in the result."""
        problems: list[str] = []
        if _out_of_order([(_RULE_ORDER[r.rule],) for r in self.header_rules]):
            problems.append("header_rules not in rule order (K33)")
        if _out_of_order([(*line_key(r.line_id), _RULE_ORDER[r.rule]) for r in self.line_rules]):
            problems.append("line_rules not in line then rule order (K33)")
        check_keys = [
            (0, *line_key(c.line_id)) if c.check in LINE_CHECKS else (1, _CHECK_ORDER[c.check], 0)
            for c in self.checks
        ]
        if _out_of_order(check_keys):
            problems.append("checks not in C1 by line, then C2 to C4 order (K33)")
        if _out_of_order([line_key(link.line_id) for link in self.links]):
            problems.append("links not in line order (K33)")
        blocking_keys = [
            reason_key(_BLOCKING_ORDER[b.code], b.rule, b.line_id) for b in self.summary.blocking
        ]
        if _out_of_order(blocking_keys):
            problems.append("blocking not in condition, document, line, rule order (K33)")
        if len(set(blocking_keys)) != len(blocking_keys):
            problems.append("blocking has two items for one (condition, rule, line) (K33)")
        review_keys = [
            reason_key(_REVIEW_ORDER[r.code], r.rule, r.line_id)
            for r in self.summary.review_reasons
        ]
        if _out_of_order(review_keys):
            problems.append("review_reasons not in condition, document, line, rule order (K33)")
        if len(set(review_keys)) != len(review_keys):
            problems.append("review_reasons has two items for one (condition, rule, line) (K33)")
        choice_keys = [
            (_KIND_ORDER[c.kind], *(line_key(None) if c.target == "doc" else line_key(c.target)))
            for c in self.invalid_choices
        ]
        if _out_of_order(choice_keys):
            problems.append("invalid_choices not in kind then target line order (K33)")
        if len({(c.kind, c.target) for c in self.invalid_choices}) != len(self.invalid_choices):
            problems.append("invalid_choices has two items for one (kind, target)")
        return problems
