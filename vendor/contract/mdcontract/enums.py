"""Closed value sets of the contract.

Every set the rules branch on is an enum so that consumers can end each
branch with ``typing.assert_never``. The values are the spellings used in
``RULES.md`` and in the files (YAML and JSON).
"""

from __future__ import annotations

from enum import StrEnum


class FieldStatus(StrEnum):
    """State of one extracted value (FIELDS.md)."""

    READ = "read"
    ABSENT = "absent"
    UNREADABLE = "unreadable"


class DocType(StrEnum):
    """Document kind as read from the page images."""

    DELIVERY_NOTE = "delivery_note"
    PURCHASE_ORDER = "purchase_order"
    OTHER = "other"


class Route(StrEnum):
    """Branch a document takes in reconciliation (RULES.md 5.6, 갈래)."""

    INBOUND = "inbound"
    OUTBOUND = "outbound"
    NOT_TARGET = "not_target"


class Flow(StrEnum):
    """Business flow a case belongs to (입고, 수주)."""

    INBOUND = "inbound"
    OUTBOUND = "outbound"


class Lineage(StrEnum):
    """Form lineage of a case's documents."""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Level(StrEnum):
    """Degradation level of the page images."""

    CLEAN = "clean"
    SCAN = "scan"


class RuleId(StrEnum):
    """Reconciliation rules. R* for inbound, S* for outbound."""

    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"
    R5 = "R5"
    R6 = "R6"
    R7 = "R7"
    R8 = "R8"
    R9 = "R9"
    R10 = "R10"
    S1 = "S1"
    S2 = "S2"
    S5 = "S5"
    S7 = "S7"
    S9 = "S9"
    S10 = "S10"


INBOUND_RULES: tuple[RuleId, ...] = (
    RuleId.R1,
    RuleId.R2,
    RuleId.R3,
    RuleId.R4,
    RuleId.R5,
    RuleId.R6,
    RuleId.R7,
    RuleId.R8,
    RuleId.R9,
    RuleId.R10,
)
OUTBOUND_RULES: tuple[RuleId, ...] = (
    RuleId.S1,
    RuleId.S2,
    RuleId.S5,
    RuleId.S7,
    RuleId.S9,
    RuleId.S10,
)
DOC_RULES: frozenset[RuleId] = frozenset(
    {
        RuleId.R1,
        RuleId.R2,
        RuleId.R3,
        RuleId.R4,
        RuleId.R10,
        RuleId.S1,
        RuleId.S2,
        RuleId.S10,
    }
)
"""Rules whose scope (범위) is the document."""

LINE_RULES: frozenset[RuleId] = frozenset(
    {
        RuleId.R5,
        RuleId.R6,
        RuleId.R7,
        RuleId.R8,
        RuleId.R9,
        RuleId.S5,
        RuleId.S7,
        RuleId.S9,
    }
)
"""Rules whose scope (범위) is one line."""


HUMAN_BASIS_RULES: frozenset[RuleId] = frozenset(
    {RuleId.R3, RuleId.R5, RuleId.R6, RuleId.R7, RuleId.S5, RuleId.S7}
)
"""Rules with a ``MATCH(human)`` row. Only those rows give ``basis: human`` (K13)."""


class RuleResult(StrEnum):
    """The five rule results."""

    MATCH = "MATCH"
    WITHIN = "WITHIN"
    MISMATCH = "MISMATCH"
    NA = "NA"
    HUMAN = "HUMAN"


class Basis(StrEnum):
    """Whether a rule result came from the code alone or from a human choice."""

    AUTO = "auto"
    HUMAN = "human"


class CheckId(StrEnum):
    """Arithmetic checks (검산)."""

    C1 = "C1"
    C2 = "C2"
    C3 = "C3"
    C4 = "C4"


LINE_CHECKS: frozenset[CheckId] = frozenset({CheckId.C1})
DOC_CHECKS: frozenset[CheckId] = frozenset({CheckId.C2, CheckId.C3, CheckId.C4})


class CheckResult(StrEnum):
    """통과, 실패, 계산할 수 없음."""

    PASS = "pass"
    FAIL = "fail"
    NA = "na"


class Scope(StrEnum):
    """범위 of a rule or check."""

    DOC = "doc"
    LINE = "line"


class SummaryState(StrEnum):
    """The three document summary states (RULES.md 5.7)."""

    CLEAN = "clean"
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"


class BlockingCode(StrEnum):
    """One code per condition of the ``blocked`` row in RULES.md 5.7, in table order."""

    NOT_TARGET = "not_target"
    NO_LINES = "no_lines"
    HUMAN_UNRESOLVED = "human_unresolved"
    PO_NOT_MATCHED = "po_not_matched"
    LINE_NOT_LINKED = "line_not_linked"
    CONFIRMED_QTY_EMPTY = "confirmed_qty_empty"
    CUSTOMER_NOT_MATCHED = "customer_not_matched"
    QTY_UNREADABLE_OR_ZERO = "qty_unreadable_or_zero"


class ReviewCode(StrEnum):
    """One code per condition of the ``needs_review`` row in RULES.md 5.7, in table order."""

    MISMATCH = "mismatch"
    HUMAN = "human"
    CHECK_FAILED = "check_failed"
    NEEDS_CHECK = "needs_check"
    CONFIRMED_QTY_DIFFERS = "confirmed_qty_differs"


class DocStatus(StrEnum):
    """The seven document statuses (RULES.md 4)."""

    QUEUED = "queued"
    READING = "reading"
    READ_FAILED = "read_failed"
    REVIEW = "review"
    NOT_TARGET = "not_target"
    APPROVED = "approved"
    HELD = "held"


class FailureKind(StrEnum):
    """Kinds of a failed extraction (Failure.kind)."""

    TIMEOUT = "timeout"
    MALFORMED = "malformed"
    REFUSAL = "refusal"
    TRUNCATED = "truncated"
    PROVIDER_ERROR = "provider_error"
    INTERRUPTED = "interrupted"


class ChoiceKind(StrEnum):
    """Kinds of a human choice (Choice.kind)."""

    PO = "po"
    ITEM = "item"
    PO_LINE = "po_line"
    UNIT = "unit"
    DOC_TYPE = "doc_type"


DOC_TARGET_CHOICES: frozenset[ChoiceKind] = frozenset({ChoiceKind.PO, ChoiceKind.DOC_TYPE})
"""Choice kinds whose target is ``doc``. The others target a line_id."""


class ActionOutcome(StrEnum):
    """Results of ``approve`` (approved, already_approved, conflict, not_approvable)
    and ``hold`` (held, conflict)."""

    APPROVED = "approved"
    ALREADY_APPROVED = "already_approved"
    CONFLICT = "conflict"
    NOT_APPROVABLE = "not_approvable"
    HELD = "held"


APPROVE_OUTCOMES: frozenset[ActionOutcome] = frozenset(
    {
        ActionOutcome.APPROVED,
        ActionOutcome.ALREADY_APPROVED,
        ActionOutcome.CONFLICT,
        ActionOutcome.NOT_APPROVABLE,
    }
)
HOLD_OUTCOMES: frozenset[ActionOutcome] = frozenset({ActionOutcome.HELD, ActionOutcome.CONFLICT})


class ToleranceKind(StrEnum):
    """초과 납품(over), 단가 차이(price)."""

    OVER = "over"
    PRICE = "price"


class StepOp(StrEnum):
    """The six case step operations."""

    PROCESS = "process"
    CHOOSE = "choose"
    EDIT = "edit"
    CONFIRM_QTY = "confirm_qty"
    APPROVE = "approve"
    HOLD = "hold"


class SemanticCode(StrEnum):
    """The four semantic checks on an extraction result (FIELDS.md 5.1 뜻 검사)."""

    READ_WITHOUT_VALUE = "read_without_value"
    VALUE_WITHOUT_READ = "value_without_read"
    PAGE_OUT_OF_RANGE = "page_out_of_range"
    OTHER_WITH_CONTENT = "other_with_content"


class RunCommand(StrEnum):
    """Application command that produced a run folder."""

    RUN_CASE = "run_case"
    EXTRACT_BATCH = "extract_batch"


class OracleMode(StrEnum):
    """How ``run-case`` obtained extraction results.

    ``none``: every process step read by the extractor. ``all``: ``--oracle``.
    ``before_last``: ``--oracle-before-last``.
    """

    NONE = "none"
    ALL = "all"
    BEFORE_LAST = "before_last"
