"""Cases, the three answer layers, and the pack manifest (RULES.md 5.2).

Pack layout (bench repository only)::

    packs/<split>/manifest.json         Manifest
    packs/<split>/<case_id>/case.yaml   Case
    packs/<split>/<case_id>/docs/<doc_id>/source.yaml    SourceRecord (layer 1)
    packs/<split>/<case_id>/docs/<doc_id>/visible.yaml   ExtractionResult (layer 2)
    packs/<split>/<case_id>/expected.yaml                Expected (layer 3)

The application receives only ``case_input.yaml`` (``CaseInput``): a random
``case_id``, ``initial_state`` and ``steps``.

Steps are numbered from 1 in list order. ``Expected`` keys its entries by that
number and describes the acted-on document after the step.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ._types import (
    LINE_ID_PATTERN,
    PO_LINE_PATTERN,
    DecimalText,
    Ident,
    IntText,
    LineId,
    NonBlankText,
    NonEmptyText,
    PoLineRef,
    Sha256Hex,
    is_blank_reason,
    refuse_surrogates,
)
from .enums import (
    APPROVE_OUTCOMES,
    DOC_RULES,
    DOC_TARGET_CHOICES,
    HOLD_OUTCOMES,
    LINE_RULES,
    ActionOutcome,
    Basis,
    ChoiceKind,
    Flow,
    Level,
    Lineage,
    Route,
    RuleId,
    RuleResult,
    StepOp,
    SummaryState,
)
from .extraction import parse_field_path
from .reconcile_result import CheckEntry, basis_problem, route_rule_problems
from .world import PriceList, PurchaseOrder, WorldFile

_STRICT = ConfigDict(extra="forbid", frozen=True)
_LINE_ID_RE = re.compile(LINE_ID_PATTERN)
_PO_LINE_RE = re.compile(refuse_surrogates(PO_LINE_PATTERN))


class InitialState(BaseModel):
    """What a case adds on top of the world.

    ``purchase_orders`` are added purchase orders with their lines, initial received
    quantities and closed flags. ``price_lists`` are added price list rows. A purchase
    order number already used in the world is an error, not an override (RULES.md K30):
    ``initial_state_errors`` checks it against the world.
    """

    model_config = _STRICT

    purchase_orders: list[PurchaseOrder]
    price_lists: list[PriceList]

    @model_validator(mode="after")
    def _unique_numbers(self) -> InitialState:
        numbers = [po.number for po in self.purchase_orders]
        duplicates = sorted({n for n in numbers if numbers.count(n) > 1})
        if duplicates:
            raise ValueError(f"purchase order number listed twice: {duplicates}")
        return self


def initial_state_errors(world: WorldFile, initial: InitialState) -> list[str]:
    """What an initial state adds must fit the world.

    Checks the contract PR (2026-11-25) added, beyond the 4장 invariants:

    * Every partner and item an added row names exists in the world.
    * The partner of an added purchase order is a supplier (협력사); the partner of an added
      price list row is a customer (고객).

    K30 and the 4장 invariants the world keeps (T-GEN 1), applied to what is added:

    * K30: a purchase order number of the world is not used again.
    * 4장 invariant: purchase order lines and price list rows are in the item's base unit or
      in a unit with a conversion (발주 줄과 단가표의 단위는 그 품목의 기본 단위이거나 환산이
      있다). Not checked for an unknown item.
    * 4장 invariant: price list periods of one partner and item do not overlap, both ends
      included (같은 거래처·품목의 단가표 기간은 겹치지 않는다). An added row is checked
      against the world's rows and against the other added rows.
    """
    errors: list[str] = []
    known_numbers = {po.number for po in world.purchase_orders}
    partners = {p.biz_no: p for p in world.partners}
    base_units = {item.code: item.base_unit for item in world.items}
    converted = {(c.item, c.unit) for c in world.pack_conversions}

    def unit_errors(where: str, item: str, unit: str) -> list[str]:
        if item not in base_units:
            return [f"{where}: item {item} is not in the world"]
        if unit != base_units[item] and (item, unit) not in converted:
            return [f"{where}: unit {unit} is neither the base unit of {item} nor converted"]
        return []

    for po in initial.purchase_orders:
        if po.number in known_numbers:
            errors.append(f"purchase order {po.number} already exists in the world (K30)")
        partner = partners.get(po.partner)
        if partner is None:
            errors.append(f"purchase order {po.number}: partner {po.partner} is not in the world")
        elif not partner.is_supplier:
            errors.append(f"purchase order {po.number}: partner {po.partner} is not a supplier")
        for line in po.lines:
            errors.extend(
                unit_errors(f"purchase order line {po.number}#{line.line_no}", line.item, line.unit)
            )

    for number, row in enumerate(initial.price_lists, start=1):
        where = f"price list row {number} ({row.partner} {row.item})"
        partner = partners.get(row.partner)
        if partner is None:
            errors.append(f"{where}: partner {row.partner} is not in the world")
        elif not partner.is_customer:
            errors.append(f"{where}: partner {row.partner} is not a customer")
        errors.extend(unit_errors(where, row.item, row.unit))
        earlier_added = initial.price_lists[: number - 1]
        for source, others in (
            ("the world", world.price_lists),
            ("the initial state", earlier_added),
        ):
            for other in others:
                if (other.partner, other.item) == (row.partner, row.item) and (
                    row.valid_from <= other.valid_to and other.valid_from <= row.valid_to
                ):
                    errors.append(
                        f"{where}: period {row.valid_from}..{row.valid_to} overlaps "
                        f"{other.valid_from}..{other.valid_to} in {source}"
                    )
    return errors


class ProcessStep(BaseModel):
    """Upload, read (or take the given extraction), normalize, check and reconcile."""

    model_config = _STRICT

    op: Literal[StepOp.PROCESS]
    doc: Ident


class ChooseStep(BaseModel):
    """Write a ``Choice``. ``target`` is ``doc`` for po and doc_type, else a line_id.

    The value is not checked against the world here: an invalid choice is a valid step
    whose effect RULES.md 5.6 defines.
    """

    model_config = _STRICT

    op: Literal[StepOp.CHOOSE]
    doc: Ident
    kind: ChoiceKind
    target: NonEmptyText
    value: NonEmptyText

    @model_validator(mode="after")
    def _target_form(self) -> ChooseStep:
        if self.kind in DOC_TARGET_CHOICES:
            if self.target != "doc":
                raise ValueError(f"choice {self.kind.value} targets 'doc'")
        elif _LINE_ID_RE.fullmatch(self.target) is None:
            raise ValueError(f"choice {self.kind.value} targets a line_id")
        if self.kind is ChoiceKind.PO_LINE and _PO_LINE_RE.fullmatch(self.value) is None:
            raise ValueError("po_line value is '<po number>#<line_no>'")
        return self


class EditStep(BaseModel):
    """Write a ``FieldEdit``. ``path`` is ``header.<field>`` or ``line:<line_id>.<field>``."""

    model_config = _STRICT

    op: Literal[StepOp.EDIT]
    doc: Ident
    path: NonEmptyText
    value: str

    @model_validator(mode="after")
    def _path_form(self) -> EditStep:
        parse_field_path(self.path)
        return self


class ConfirmQtyStep(BaseModel):
    """Write a ``ConfirmedQty`` (integer, 0 or more, in the line's unit)."""

    model_config = _STRICT

    op: Literal[StepOp.CONFIRM_QTY]
    doc: Ident
    line_id: LineId
    qty: IntText


class ApproveStep(BaseModel):
    """RULES.md 5.8 ``approve``. ``reason`` null means no reason was given.

    K27: ``run-case`` calls ``approve`` with the ``row_version`` and digest of a screen
    of this document opened right before the step. A step therefore never meets a
    stale-screen conflict; stale digests (G4) are the app's own tests.
    """

    model_config = _STRICT

    op: Literal[StepOp.APPROVE]
    doc: Ident
    reason: NonBlankText | None


class HoldStep(BaseModel):
    """RULES.md 5.8 ``hold``. A reason is required (K25).

    K27: called with the ``row_version`` of a screen opened right before the step.
    """

    model_config = _STRICT

    op: Literal[StepOp.HOLD]
    doc: Ident
    reason: NonBlankText


Step = Annotated[
    ProcessStep | ChooseStep | EditStep | ConfirmQtyStep | ApproveStep | HoldStep,
    Field(discriminator="op"),
]


class Case(BaseModel):
    """``case.yaml``. ``tags`` name the exception types the case covers."""

    model_config = _STRICT

    case_id: Ident
    flow: Flow
    lineage: Lineage
    variant: NonEmptyText
    txn_group: NonEmptyText
    tags: list[str]
    initial_state: InitialState
    steps: list[Step]

    @model_validator(mode="after")
    def _has_steps(self) -> Case:
        if not self.steps:
            raise ValueError("a case has at least one step")
        return self


class CaseInput(BaseModel):
    """``case_input.yaml`` handed to the application: no flow, lineage, variant,
    txn_group or tags."""

    model_config = _STRICT

    case_id: Ident
    initial_state: InitialState
    steps: list[Step]


def case_input_from_case(case: Case, case_id: str) -> CaseInput:
    """Strip a case down to what the application may see, under a new ``case_id``."""
    return CaseInput(case_id=case_id, initial_state=case.initial_state, steps=list(case.steps))


class SourceRecord(BaseModel):
    """``source.yaml`` (layer 1): the generation record. Not used for scoring.

    Only ``doc`` (the doc_id) is fixed; the generator may add any other keys.
    """

    model_config = ConfigDict(extra="allow", frozen=True)

    doc: Ident


class ExpectedRuleDetail(BaseModel):
    """The scored parts of a rule's detail.

    * R8: ``remaining_before``, ``remaining_after``, ``excess`` (base unit).
    * R3 HUMAN: ``candidates_must_include``, purchase orders the candidate list must contain.
    * R6: ``po_line``, the purchase order line the line is linked to.
    """

    model_config = _STRICT

    remaining_before: DecimalText | None = None
    remaining_after: DecimalText | None = None
    excess: DecimalText | None = None
    candidates_must_include: list[str] | None = None
    po_line: PoLineRef | None = None


class ExpectedHeaderRule(BaseModel):
    model_config = _STRICT

    rule: RuleId
    result: RuleResult
    basis: Basis
    detail: ExpectedRuleDetail | None = None

    @model_validator(mode="after")
    def _scope(self) -> ExpectedHeaderRule:
        if self.rule not in DOC_RULES:
            raise ValueError(f"{self.rule.value} is not a document-scope rule")
        problem = basis_problem(self.rule, self.result, self.basis)
        if problem is not None:
            raise ValueError(problem)
        return self


class ExpectedLineRule(BaseModel):
    model_config = _STRICT

    line_id: LineId
    rule: RuleId
    result: RuleResult
    basis: Basis
    detail: ExpectedRuleDetail | None = None

    @model_validator(mode="after")
    def _scope(self) -> ExpectedLineRule:
        if self.rule not in LINE_RULES:
            raise ValueError(f"{self.rule.value} is not a line-scope rule")
        problem = basis_problem(self.rule, self.result, self.basis)
        if problem is not None:
            raise ValueError(problem)
        return self


class ExpectedSummary(BaseModel):
    model_config = _STRICT

    state: SummaryState


class ExpectedReconcile(BaseModel):
    """The scored parts of ``ReconcileResult`` for the acted-on document."""

    model_config = _STRICT

    route: Route
    header_rules: list[ExpectedHeaderRule]
    line_rules: list[ExpectedLineRule]
    checks: list[CheckEntry]
    summary: ExpectedSummary

    @model_validator(mode="after")
    def _route(self) -> ExpectedReconcile:
        problems = route_rule_problems(
            self.route, [r.rule for r in self.header_rules] + [r.rule for r in self.line_rules]
        )
        if self.route is Route.NOT_TARGET and (
            self.checks or self.summary.state is not SummaryState.BLOCKED
        ):
            problems.append("route not_target has no checks and is blocked (K26)")
        if problems:
            raise ValueError("; ".join(problems))
        return self


class PoLineState(BaseModel):
    """A purchase order line after a step, in base units.

    ``remaining`` = max(qty - initial_received_qty - allocated, 0).
    ``over_qty`` = max(initial_received_qty + allocated - qty, 0).
    """

    model_config = _STRICT

    po_line: PoLineRef
    remaining: DecimalText
    over_qty: DecimalText


class ExpectedStep(BaseModel):
    """Layer 3 for one step: the acted-on document after the step.

    ``reconcile`` is always present: layer 2 is an extraction result, and a document with
    an extraction result always has a reconciliation result (K26; for route not_target it
    is the minimal blocked result). Read failures exist only in run output.
    ``outcome`` is set exactly for approve and hold steps.
    ``po_lines`` lists the purchase order lines the case asserts (a subset is allowed),
    from the ledger after the step (K15).
    """

    model_config = _STRICT

    step: int
    doc: Ident
    reconcile: ExpectedReconcile
    outcome: ActionOutcome | None
    po_lines: list[PoLineState]

    @model_validator(mode="after")
    def _outcome(self) -> ExpectedStep:
        if (
            self.outcome is ActionOutcome.APPROVED
            and self.reconcile.summary.state is SummaryState.BLOCKED
        ):
            raise ValueError("a blocked document cannot be approved")
        return self


class Expected(BaseModel):
    """``expected.yaml`` (layer 3)."""

    model_config = _STRICT

    case_id: Ident
    steps: list[ExpectedStep]


def approve_problems(
    reason: str | None, state: SummaryState, outcome: ActionOutcome | None
) -> list[str]:
    """Outcomes of a ``run-case`` approve step that 5.8 rules out (F8), under K27.

    5.8 checks status, ``row_version`` and digest before the reason and the summary
    (K36). Under K27 every ``run-case`` step opens a fresh screen, so a step never fails
    on ``row_version`` or digest; this check is about such steps only. ``state`` is the
    summary of the document's reconcile result after the step:

    * a new approval of a needs_review document needs the step's reason;
    * an approve without a reason on a needs_review document is not_approvable;
    * an approve on a blocked document is not_approvable;
    * ``already_approved`` and ``conflict`` are decided before reason and summary (5.8 steps
      1 to 3, K9, K36), so neither is checked against them.

    A blank reason counts as no reason (K36): ``is_blank_reason``, whose "공백" is the
    Unicode White_Space set (K50).

    The K27 rule that an approve step never ends in conflict is checked on the answer side
    only (``approve_step_conflict``, called by ``expected_case_errors``), not here: this
    function also runs on the application's run output, where a conflict on an approve step
    is scored as wrong instead of making the run folder unreadable.
    """
    problems: list[str] = []
    if outcome in {ActionOutcome.ALREADY_APPROVED, ActionOutcome.CONFLICT}:
        return problems
    no_reason = reason is None or is_blank_reason(reason)
    if state is SummaryState.NEEDS_REVIEW and no_reason:
        if outcome is not ActionOutcome.NOT_APPROVABLE:
            problems.append(
                "under K27, an approve without a reason on needs_review must be "
                f"not_approvable, not {outcome}"
            )
    if state is SummaryState.BLOCKED and outcome is not ActionOutcome.NOT_APPROVABLE:
        problems.append(
            f"under K27, an approve on a blocked document must be not_approvable, not {outcome}"
        )
    return problems


def approve_step_conflict(
    step: ProcessStep | ChooseStep | EditStep | ConfirmQtyStep | ApproveStep | HoldStep,
    outcome: ActionOutcome | None,
) -> str | None:
    """K27: a ``run-case`` approve step never ends in conflict.

    The step opens a fresh screen, so ``row_version`` and digest always match; a status that
    is not review gives not_approvable (5.8 step 1), not conflict. A hold step may still end
    in conflict (K25). Returns the problem, or ``None``.
    """
    if isinstance(step, ApproveStep) and outcome is ActionOutcome.CONFLICT:
        return "an approve step never ends in conflict (K27)"
    return None


def expected_case_errors(case: Case, expected: Expected) -> list[str]:
    """Cross-file consistency of ``expected.yaml`` with ``case.yaml``.

    Every step of the case has exactly one expected entry (F9). Each entry names the
    step's document, has an outcome exactly for approve and hold, and its outcome is one
    5.8 allows for the step's reason and the expected summary (F8). An approve step is
    never expected to end in conflict (K27, ``approve_step_conflict``).
    """
    errors: list[str] = []
    if expected.case_id != case.case_id:
        errors.append(f"case_id {expected.case_id!r} != {case.case_id!r}")
    numbers = [entry.step for entry in expected.steps]
    missing = sorted(set(range(1, len(case.steps) + 1)) - set(numbers))
    if missing:
        errors.append(f"steps without an expected entry: {missing}")
    seen: set[int] = set()
    for entry in expected.steps:
        if entry.step in seen:
            errors.append(f"step {entry.step} listed twice")
        seen.add(entry.step)
        if not 1 <= entry.step <= len(case.steps):
            errors.append(f"step {entry.step} outside 1..{len(case.steps)}")
            continue
        step = case.steps[entry.step - 1]
        if entry.doc != step.doc:
            errors.append(f"step {entry.step}: doc {entry.doc!r} != step doc {step.doc!r}")
        allowed = _allowed_outcomes(step)
        if allowed is None and entry.outcome is not None:
            errors.append(f"step {entry.step}: {step.op.value} has no outcome")
        if allowed is not None and entry.outcome not in allowed:
            errors.append(f"step {entry.step}: outcome {entry.outcome} not allowed for {step.op}")
        conflict = approve_step_conflict(step, entry.outcome)
        if conflict is not None:
            errors.append(f"step {entry.step}: {conflict}")
        if isinstance(step, ApproveStep):
            errors.extend(
                f"step {entry.step}: {problem}"
                for problem in approve_problems(
                    step.reason, entry.reconcile.summary.state, entry.outcome
                )
            )
    return errors


def _allowed_outcomes(
    step: ProcessStep | ChooseStep | EditStep | ConfirmQtyStep | ApproveStep | HoldStep,
) -> frozenset[ActionOutcome] | None:
    if isinstance(step, ApproveStep):
        return APPROVE_OUTCOMES
    if isinstance(step, HoldStep):
        return HOLD_OUTCOMES
    return None


class ManifestPage(BaseModel):
    """One page image of a pack: ``path`` is relative to the split folder."""

    model_config = _STRICT

    doc: Ident
    level: Level
    page: int
    path: NonEmptyText
    sha256: Sha256Hex


class Manifest(BaseModel):
    """``packs/<split>/manifest.json``."""

    model_config = _STRICT

    split: NonEmptyText
    contract_version: NonEmptyText
    cases: list[Ident]
    tuning_sample: list[Ident]
    pages: list[ManifestPage]
