"""Approval and hold (plan 5.8, RULES.md 5.8 with K9, K25, K26, K36; ``docs/LEDGER.md``).

``approve(doc_id, row_version, digest, reason, actor)`` and ``hold(doc_id, row_version,
reason, actor)`` are what the screen (WI-012) and ``mda run-case`` call. Each is one
``BEGIN IMMEDIATE`` transaction (Django's ``atomic`` under the configured
``transaction_mode``): the write lock is taken before the document is read, so nothing can
change between the checks and the writes.

``approve``, in this order (5.8):

1. The document is read. Approved: ``AlreadyApproved``, before ``row_version``, digest and
   reason are looked at (K9). Any other status than review: ``NotApprovable``.
2. ``row_version`` differs: ``Conflict``.
3. Every input is read again inside this transaction and the document reconciled again
   (``mda.review_inputs.reconcile_document``, whose read snapshot is this transaction). A
   digest other than the one the screen sent: ``Conflict``.
4. blocked: ``NotApprovable``; needs_review with a blank reason (empty or only Unicode
   White_Space, K36, K50): ``NotApprovable``.
5. The result is written as the ``DecisionSnapshot``; for an inbound document one
   ``Allocation`` per ``links`` entry (``qty_base``, base units, K39). An outbound document
   allocates nothing (5.6).
6. The event (``approved``, linked to the snapshot, which carries the
   ``review_reasons``), the reason as ``EventText`` when it is not blank, the status
   approved and ``row_version`` + 1.

``hold``: the reason is required (a blank one is refused before anything, ``LedgerInputError``;
K25). Then in one transaction: a status other than review, not_target or read_failed is a
``Conflict`` (K25), and so is another ``row_version``; the digest is not looked at. The
snapshot is the reconciliation of that moment: the full result for a document under review,
the minimal blocked result for route not_target, no result for a failed read (K26). No
allocation. Then the event, the reason, the status held and ``row_version`` + 1.

A result that refuses (``AlreadyApproved``, ``Conflict``, ``NotApprovable``) writes nothing.
An exception anywhere rolls the whole transaction back. The 4장 triggers
(``mda/migrations/0003_approve_ledger.py``, ``0004_replace_keys.py``) refuse the same writes
at the database; ``docs/LEDGER.md`` says what they guard and what only this code does.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, assert_never

from django.db import connection, transaction
from mdcontract._types import is_blank_reason
from mdcontract.enums import ActionOutcome, DocStatus, Route, SummaryState
from mdcontract.reconcile_result import ReconcileResult

from mda.models import Allocation, DecisionSnapshot, Document, Event, EventText, EventType
from mda.review_inputs import reconcile_document, sqlite_in_transaction

__all__ = [
    "HOLDABLE_STATUSES",
    "AlreadyApproved",
    "ApproveResult",
    "Approved",
    "Conflict",
    "ConflictWhy",
    "Held",
    "HoldResult",
    "LedgerInputError",
    "NotApprovable",
    "NotApprovableWhy",
    "approve",
    "hold",
    "outcome_of",
]

HOLDABLE_STATUSES: Final = frozenset(
    {DocStatus.REVIEW, DocStatus.NOT_TARGET, DocStatus.READ_FAILED}
)
"""K25: hold from these statuses only (plan 4's transitions)."""


class LedgerInputError(ValueError):
    """The call itself is malformed (a value of the wrong type, no such document, a blank
    hold reason, a text that cannot be stored, called inside an open transaction). Nothing
    was written. Not one of 5.8's results."""


class ConflictWhy(StrEnum):
    STATUS = "status"  # hold only (K25)
    ROW_VERSION = "row_version"
    DIGEST = "digest"  # approve only


class NotApprovableWhy(StrEnum):
    STATUS = "status"
    BLOCKED = "blocked"
    NO_REASON = "no_reason"


@dataclass(frozen=True, slots=True)
class Approved:
    row_version: int
    snapshot_id: int


@dataclass(frozen=True, slots=True)
class AlreadyApproved:
    pass


@dataclass(frozen=True, slots=True)
class Conflict:
    why: ConflictWhy


@dataclass(frozen=True, slots=True)
class NotApprovable:
    why: NotApprovableWhy


@dataclass(frozen=True, slots=True)
class Held:
    row_version: int
    snapshot_id: int


type ApproveResult = Approved | AlreadyApproved | Conflict | NotApprovable
type HoldResult = Held | Conflict


def outcome_of(result: ApproveResult | HoldResult) -> ActionOutcome:
    """The contract's ``ActionOutcome`` of a result (``StepOutput.outcome``)."""
    match result:
        case Approved():
            return ActionOutcome.APPROVED
        case AlreadyApproved():
            return ActionOutcome.ALREADY_APPROVED
        case Conflict():
            return ActionOutcome.CONFLICT
        case NotApprovable():
            return ActionOutcome.NOT_APPROVABLE
        case Held():
            return ActionOutcome.HELD
        case _:
            assert_never(result)


# --- input checks (before any transaction) ---------------------------------------------------


def _storable(text: str, what: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise LedgerInputError(f"{what} is not storable text: {error}") from error


def _check_call(doc_id: object, row_version: object, reason: object, actor: object) -> None:
    if type(doc_id) is not int:
        raise LedgerInputError("doc_id is an integer")
    if type(row_version) is not int:  # bool is not a version either
        raise LedgerInputError("row_version is the integer the screen showed")
    if reason is not None:
        if type(reason) is not str:
            raise LedgerInputError("a reason is text or None")
        _storable(reason, "the reason")
    if type(actor) is not str or not actor:
        raise LedgerInputError("actor names who acts")
    _storable(actor, "the actor")
    # 5.8 wants this function's own BEGIN IMMEDIATE: inside an open transaction Django's
    # atomic would only make a savepoint, and the write lock might be taken too late. With
    # autocommit off it would make a savepoint too, even before any SQL opened a transaction.
    opened = connection.connection is not None and sqlite_in_transaction()
    if connection.in_atomic_block or opened:
        raise LedgerInputError("approve and hold open their own transaction; one is open")
    if not connection.get_autocommit():
        raise LedgerInputError("approve and hold open their own transaction; autocommit is off")


# --- the writes, one function each (tests put a failure after any of them) --------------------


def _write_snapshot(document: Document, result: ReconcileResult | None) -> DecisionSnapshot:
    return DecisionSnapshot.objects.create(
        document=document,
        result_json=None if result is None else result.model_dump_json(),
        digest=None if result is None else result.digest,
    )


def _write_allocation(document: Document, line_id: str, po_line: str, qty_base: str) -> None:
    Allocation.objects.create(
        document=document, line_id=line_id, po_line=po_line, qty_base=qty_base
    )


def _write_allocations(document: Document, result: ReconcileResult) -> None:
    """5.8 step 5: one row per link of an inbound document; none otherwise (5.6: an outbound
    document has no allocation)."""
    route = result.route
    match route:
        case Route.INBOUND:
            for link in result.links:
                if link.qty_base is None:  # pragma: no cover - such a document is blocked
                    raise RuntimeError(f"line {link.line_id} has no confirmed quantity")
                _write_allocation(document, link.line_id, link.po_line, link.qty_base)
        case Route.OUTBOUND | Route.NOT_TARGET:
            pass
        case _:
            assert_never(route)


def _write_event(
    document: Document, actor: str, kind: EventType, after: DocStatus, snapshot: DecisionSnapshot
) -> Event:
    return Event.objects.create(
        actor=actor,
        document=document,
        type=kind.value,
        from_status=document.status,
        to_status=after.value,
        snapshot=snapshot,
    )


def _write_reason(event: Event, reason: str | None) -> None:
    if reason is not None and not is_blank_reason(reason):
        EventText.objects.create(event=event, text=reason)


def _set_status(document: Document, after: DocStatus) -> int:
    document.status = after.value
    document.row_version += 1
    document.save(update_fields=["status", "row_version"])
    return document.row_version


def _decide(
    document: Document,
    actor: str,
    kind: EventType,
    after: DocStatus,
    snapshot: DecisionSnapshot,
    reason: str | None,
) -> int:
    """5.8 step 6: the event (with its snapshot), the reason, the status and row_version."""
    event = _write_event(document, actor, kind, after, snapshot)
    _write_reason(event, reason)
    return _set_status(document, after)


# --- approve and hold ------------------------------------------------------------------------


def _document(doc_id: int) -> Document:
    document = Document.objects.filter(pk=doc_id).first()
    if document is None:
        raise LedgerInputError(f"no document {doc_id}")
    return document


def approve(
    doc_id: int, row_version: int, digest: str, reason: str | None, actor: str
) -> ApproveResult:
    """5.8 ``approve`` (see the module docstring). ``row_version`` and ``digest`` are those of
    the screen the person approved on; ``reason`` may be None. Raises ``LedgerInputError``
    for a malformed call."""
    _check_call(doc_id, row_version, reason, actor)
    if type(digest) is not str:
        raise LedgerInputError("digest is the text the screen showed")
    with transaction.atomic():
        document = _document(doc_id)
        status = DocStatus(document.status)
        if status is DocStatus.APPROVED:
            return AlreadyApproved()  # K9: before row_version, digest and reason
        if status is not DocStatus.REVIEW:
            return NotApprovable(NotApprovableWhy.STATUS)
        if document.row_version != row_version:
            return Conflict(ConflictWhy.ROW_VERSION)
        result = reconcile_document(document.pk)
        if result is None:  # pragma: no cover - a document under review has an extraction
            raise RuntimeError(f"document {document.pk} under review has no result")
        if result.digest != digest:
            return Conflict(ConflictWhy.DIGEST)
        state = result.summary.state
        match state:
            case SummaryState.BLOCKED:
                return NotApprovable(NotApprovableWhy.BLOCKED)
            case SummaryState.NEEDS_REVIEW:
                if reason is None or is_blank_reason(reason):
                    return NotApprovable(NotApprovableWhy.NO_REASON)
            case SummaryState.CLEAN:
                pass
            case _:
                assert_never(state)
        snapshot = _write_snapshot(document, result)
        _write_allocations(document, result)
        version = _decide(document, actor, EventType.APPROVED, DocStatus.APPROVED, snapshot, reason)
        return Approved(row_version=version, snapshot_id=snapshot.pk)


def hold(doc_id: int, row_version: int, reason: str, actor: str) -> HoldResult:
    """5.8 ``hold`` (see the module docstring). Raises ``LedgerInputError`` for a malformed
    call, a blank reason included (K25: refused before hold)."""
    given: object = reason  # a caller outside the type checker may pass None
    if not isinstance(given, str) or is_blank_reason(given):
        raise LedgerInputError("a hold needs a reason (K25)")
    _check_call(doc_id, row_version, reason, actor)
    with transaction.atomic():
        document = _document(doc_id)
        if DocStatus(document.status) not in HOLDABLE_STATUSES:
            return Conflict(ConflictWhy.STATUS)
        if document.row_version != row_version:
            return Conflict(ConflictWhy.ROW_VERSION)
        # None for a failed read (K26); the minimal blocked result for route not_target.
        result = reconcile_document(document.pk)
        snapshot = _write_snapshot(document, result)
        version = _decide(document, actor, EventType.HELD, DocStatus.HELD, snapshot, reason)
        return Held(row_version=version, snapshot_id=snapshot.pk)
