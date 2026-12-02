"""The inputs of ``reconcile`` filled from the database (RULES.md 5.6 first bullet, 5.7, 5.8).

``reconcile_document(document_id)`` reads one document's current inputs and the rows 5.6
names, and calls ``mda.reconcile.reconcile``:

* ``ctx``: the document's ``seq`` and ``sha256``.
* ``doc``: ``normalize`` of its newest extraction with that version's ``FieldEdit`` rows in
  the order written, with the master data's unit aliases.
* ``choices``, ``confirmed``: that version's ``Choice`` (plus ``doc_type`` choices of any
  version) and ``ConfirmedQty`` rows in the order written (``mda.jobs.current_inputs``).
* ``master``: ``mda.master.master_snapshot()`` (the tables, checked against
  ``master_version``).
* ``ledger`` (``ledger_for``): the allocation sums of exactly the purchase orders 5.6 names,
  chosen from data, not from any rule's result: every order whose partner's number is the
  normalized ``supplier_biz_no``, the order whose number is the normalized ``po_number``,
  and the order the ``po`` choice in effect (the last one, valid or not) names. An order
  that does not exist is not covered. Narrowing it to these orders is what keeps a
  digest unchanged when another partner's document is approved (5.8).
* ``prior`` (``prior_for``): the documents with a smaller ``seq`` whose status is review,
  approved or held, chosen by seq and status only (K17: a read_failed, not_target, queued
  or reading document is not there, whatever its file hash). A document under review is
  given by ``prior_doc`` with its route from ``route_of`` (its own choices).

What is not here yet:

* Allocation sums. There is no ``Allocation`` table before WI-011 (approval writes it), so
  nothing is allocated: ``allocated_sums`` is the one place WI-011 fills.
* Approved and held documents. 5.6 reads their ``DecisionSnapshot`` instead of
  reconciling them, and an approved or held earlier document's route comes from its
  snapshot (K17: one held after a failed read or as not_target has its file hash only).
  WI-011 adds the snapshot; until then both raise ``SnapshotNotAvailable``.

All of these are read in one read transaction (``read_snapshot``), so they come from one
point in time. WI-011's approve calls ``reconcile_document`` inside its own write
transaction (``BEGIN IMMEDIATE``, 5.8 step 3), which is then the snapshot.

``po_line_states`` gives the purchase order lines' remaining and over quantities after a
step (K15, ``PoLineState``), from the same ledger.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from django.db import connection
from mdcontract.case import PoLineState
from mdcontract.enums import ChoiceKind, DocStatus
from mdcontract.extraction import ExtractionResult
from mdcontract.reconcile_result import ReconcileResult

from mda.canonical import decimal_fraction, decimal_text, digits_to_int, int_text
from mda.jobs import DOC_TARGET, current_inputs
from mda.master import master_snapshot
from mda.models import Document
from mda.normalize import FieldEdit as EditValue
from mda.normalize import NormalizedDoc, normalize
from mda.reconcile import prior_doc, reconcile, route_of
from mda.reconcile_inputs import Choice as ChoiceValue
from mda.reconcile_inputs import ConfirmedQty as ConfirmedQtyValue
from mda.reconcile_inputs import (
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    RuleConfig,
    effective_choices,
)

__all__ = [
    "PRIOR_STATUSES",
    "DocInputs",
    "SnapshotNotAvailable",
    "allocated_sums",
    "doc_inputs",
    "ledger_for",
    "po_line_states",
    "prior_for",
    "read_snapshot",
    "reconcile_document",
]

PRIOR_STATUSES: Final = frozenset({DocStatus.REVIEW, DocStatus.APPROVED, DocStatus.HELD})
"""5.6 ``prior``: earlier documents in these statuses (K17)."""
_NO_RESULT: Final = frozenset({DocStatus.QUEUED, DocStatus.READING, DocStatus.READ_FAILED})
"""K26: a document in these statuses has no reconcile result."""
_DECIDED: Final = frozenset({DocStatus.APPROVED, DocStatus.HELD})
_STORED_INT: Final = re.compile("0|[1-9][0-9]*")


class SnapshotNotAvailable(NotImplementedError):
    """An approved or held document is read from its ``DecisionSnapshot`` (5.6), which
    WI-011 adds. It is never reconciled again."""


@dataclass(frozen=True)
class DocInputs:
    """One document's own inputs of ``reconcile``."""

    ctx: DocContext
    doc: NormalizedDoc
    choices: list[ChoiceValue]
    confirmed: list[ConfirmedQtyValue]


def _stored_qty(text: str) -> int:
    if _STORED_INT.fullmatch(text) is None:
        raise ValueError(f"a stored confirmed quantity is not an integer: {text!r}")
    return digits_to_int(text)


def doc_inputs(document: Document, master: MasterSnapshot) -> DocInputs:
    """The document's newest extraction normalized with its edits, and its choices and
    confirmed quantities, as values. Raises ``ValueError`` for a document without an
    extraction."""
    inputs = current_inputs(document)
    if inputs.extraction is None:
        raise ValueError(f"document {document.pk} has no extraction")
    result = ExtractionResult.model_validate_json(inputs.extraction.result_json)
    edits = [EditValue(path=row.path, value=row.value) for row in inputs.field_edits]
    return DocInputs(
        ctx=DocContext(seq=document.seq, sha256=document.sha256),
        doc=normalize(result, edits, master.unit_aliases()),
        choices=[
            ChoiceValue(kind=ChoiceKind(row.kind), target=row.target, value=row.value)
            for row in inputs.choices
        ],
        confirmed=[
            ConfirmedQtyValue(line_id=row.line_id, qty=_stored_qty(row.qty))
            for row in inputs.confirmed
        ],
    )


def allocated_sums(po_numbers: Collection[str]) -> dict[str, Fraction]:
    """``Allocation.qty_base`` summed per purchase order line (``<number>#<line_no>``, base
    units) of these orders, added in Python (``docs/CONVENTIONS.md``). WI-011 creates the
    ``Allocation`` table and fills this in; before it nothing is allocated."""
    del po_numbers
    return {}


def ledger_for(
    doc: NormalizedDoc, choices: Sequence[ChoiceValue], master: MasterSnapshot
) -> LedgerView:
    """The ledger 5.6 names for this document (see the module docstring)."""
    orders = master.world.purchase_orders
    known = {order.number for order in orders}
    numbers: set[str] = set()
    supplier = doc.header.supplier_biz_no.as_text()
    if supplier is not None:
        numbers |= {order.number for order in orders if order.partner == supplier}
    written = doc.header.po_number.as_text()
    if written is not None and written in known:
        numbers.add(written)
    chosen = effective_choices(choices, [line.line_id for line in doc.lines]).get(
        (ChoiceKind.PO, DOC_TARGET)
    )
    if chosen is not None and chosen.value in known:
        numbers.add(chosen.value)
    return LedgerView(po_numbers=frozenset(numbers), allocated=allocated_sums(numbers))


def prior_for(document: Document, master: MasterSnapshot) -> list[PriorDoc]:
    """5.6 ``prior``: the earlier documents in review, approved or held, in seq order."""
    earlier = Document.objects.filter(
        seq__lt=document.seq, status__in=[status.value for status in PRIOR_STATUSES]
    ).order_by("seq")
    found: list[PriorDoc] = []
    for row in earlier:
        status = DocStatus(row.status)
        if status in _DECIDED:
            raise SnapshotNotAvailable(
                f"earlier document {row.pk} is {status.value}: its route comes from its "
                "decision snapshot (WI-011)"
            )
        inputs = doc_inputs(row, master)
        route = route_of(inputs.doc, inputs.choices)
        found.append(prior_doc(row.sha256, route, inputs.doc))
    return found


@contextmanager
def read_snapshot() -> Iterator[None]:
    """One SQLite read transaction around the reads of one reconciliation: in WAL mode every
    read in it sees the database as of its first read, so the document, its inputs, the
    ledger's orders and the earlier documents come from one point in time even while
    another connection writes (a worker finishing a read, a person's edit).

    Whether a transaction is open is read from the SQLite connection itself
    (``in_transaction``), whatever Django thinks: inside one already (WI-011's approve runs
    ``reconcile_document`` in its ``BEGIN IMMEDIATE`` write transaction; an ``atomic``
    block; a connection whose autocommit was turned off and that has begun), that
    transaction is the snapshot, and it is left open as it was. Otherwise this one is
    started with ``BEGIN DEFERRED`` (Django's own transactions begin ``IMMEDIATE``, which
    takes the write lock; a read must not) and is ended here, and only here: committed, or
    rolled back on an exception. So it nests: ``read_snapshot`` inside ``read_snapshot`` or
    inside ``atomic`` uses the outer transaction. Nothing inside may open a Django
    ``atomic`` block while this one is open (the reads here do not).
    """
    connection.ensure_connection()
    if _sqlite_in_transaction():
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("BEGIN DEFERRED")
    try:
        yield
    except BaseException:
        if _sqlite_in_transaction():
            with connection.cursor() as cursor:
                cursor.execute("ROLLBACK")
        raise
    if _sqlite_in_transaction():
        with connection.cursor() as cursor:
            cursor.execute("COMMIT")


def _sqlite_in_transaction() -> bool:
    """Whether the SQLite connection has a transaction open (``sqlite3.Connection``)."""
    raw: object = connection.connection
    if not isinstance(raw, sqlite3.Connection):  # pragma: no cover - SQLite only
        raise RuntimeError("read_snapshot needs the SQLite connection")
    return raw.in_transaction


def reconcile_document(
    document_id: int, master: MasterSnapshot | None = None
) -> ReconcileResult | None:
    """The reconciliation of a document as it is now in the database, or None when its
    status has no result (K26: queued, reading, read_failed). A not_target document gets
    its result too (the minimal blocked one, or the full one after a ``doc_type`` choice;
    K26, K28). Raises ``SnapshotNotAvailable`` for an approved or held document, and when
    an earlier approved or held document would be in ``prior`` (WI-011)."""
    with read_snapshot():
        document = Document.objects.get(pk=document_id)
        status = DocStatus(document.status)
        if status in _NO_RESULT:
            return None
        if status in _DECIDED:
            raise SnapshotNotAvailable(
                f"document {document.pk} is {status.value}: read its decision snapshot (WI-011)"
            )
        snapshot = master_snapshot() if master is None else master
        inputs = doc_inputs(document, snapshot)
        ledger = ledger_for(inputs.doc, inputs.choices, snapshot)
        prior = prior_for(document, snapshot)
    return reconcile(
        inputs.ctx,
        inputs.doc,
        inputs.choices,
        inputs.confirmed,
        snapshot,
        RuleConfig(),
        ledger,
        prior,
    )


def po_line_states(master: MasterSnapshot, allocated: Mapping[str, Fraction]) -> list[PoLineState]:
    """Every purchase order line of the master data (the world and the case's initial
    state), by number (code point order) and line number, with ``remaining`` =
    max(ordered - initially received - allocated, 0) and ``over_qty`` =
    max(initially received + allocated - ordered, 0), in base units (K15, K39)."""
    world = master.world
    base_units = {item.code: item.base_unit for item in world.items}
    factors = {(c.item, c.unit): decimal_fraction(c.per_base) for c in world.pack_conversions}
    states: list[PoLineState] = []
    for order in sorted(world.purchase_orders, key=lambda order: order.number):
        for line in sorted(order.lines, key=lambda line: line.line_no):
            factor = (
                Fraction(1)
                if line.unit == base_units[line.item]
                else factors[(line.item, line.unit)]
            )
            ref = f"{order.number}#{int_text(line.line_no)}"
            ordered = decimal_fraction(line.qty) * factor
            received = decimal_fraction(line.initial_received_qty) * factor + allocated.get(
                ref, Fraction(0)
            )
            states.append(
                PoLineState(
                    po_line=ref,
                    remaining=decimal_text(max(ordered - received, Fraction(0))),
                    over_qty=decimal_text(max(received - ordered, Fraction(0))),
                )
            )
    return states
