"""Helpers for the approval and hold tests (``mda/ledger.py``, ``docs/LEDGER.md``).

The world is ``tests.reconcile_builders.world()``: supplier A, our company, EX-100 with an
over tolerance of 10 % for A and EX-200 with none (the default: pct 0). Expected results
are read from RULES.md by hand.

``note(qty, number)`` is a one-line delivery note from A to us of ``qty`` EA of EX-100 at
1,000 won against ``PO-1001`` (amount, supply, 10 % tax and total consistent). Every test
document gets its own document number and page image, so R10 (duplicates) stays MATCH and
adds no needs_review of its own.
"""

from fractions import Fraction
from typing import Final

from mdcontract.case import InitialState
from mdcontract.extraction import ExtractionResult, Field

from mda.ledger import ApproveResult, HoldResult, approve, hold
from mda.models import (
    Allocation,
    Choice,
    ConfirmedQty,
    DecisionSnapshot,
    Document,
    Event,
    EventText,
    Extraction,
    FieldEdit,
    Job,
)
from mda.review_inputs import allocated_sums, review_view
from tests.case_builders import read_given
from tests.extraction_builders import extraction, header, line, read
from tests.reconcile_builders import A, order_row, po_line_row

ACTOR: Final = "tester"
REASON: Final = "인수증으로 확인했다"


def initial(
    qty: str = "100", received: str = "0", item: str = "EX-100", number: str = "PO-1001"
) -> InitialState:
    """One open purchase order of A with one line of ``qty`` EA of ``item`` at 1,000."""
    return InitialState.model_validate(
        {
            "purchase_orders": [
                order_row(
                    number,
                    A,
                    "2026-10-20",
                    [po_line_row(1, item, "EA", qty, "1000", received=received)],
                )
            ],
            "price_lists": [],
        }
    )


def note(
    qty: int,
    number: str,
    *,
    item: str = "EX-100",
    po_number: str = "PO-1001",
    qty_field: Field | None = None,
) -> ExtractionResult:
    amount = qty * 1000
    tax = amount // 10
    return extraction(
        header(
            doc_number=read(number),
            po_number=read(po_number),
            supply_amount=read(str(amount)),
            tax_amount=read(str(tax)),
            total_amount=read(str(amount + tax)),
        ),
        [
            line(
                item_code=read(item),
                qty=read(str(qty)) if qty_field is None else qty_field,
                amount=read(str(amount)),
            )
        ],
    )


_shades = iter(range(1, 9000))


def read_note(result: ExtractionResult) -> Document:
    """Upload a page of its own (a new image every call) and read it with ``result``."""
    return read_given(result, shade=next(_shades))


def fresh(document: Document) -> Document:
    return Document.objects.get(pk=document.pk)


def approve_now(document: Document, reason: str | None = None) -> ApproveResult:
    """Approve on a screen opened right now (K27)."""
    view = review_view(document.pk)
    digest = "" if view.digest is None else view.digest
    return approve(document.pk, view.row_version, digest, reason, ACTOR)


def hold_now(document: Document, reason: str = REASON) -> HoldResult:
    view = review_view(document.pk)
    return hold(document.pk, view.row_version, reason, ACTOR)


def counts() -> dict[str, int]:
    """Rows of every table approval, hold and the review writes touch."""
    return {
        "event": Event.objects.count(),
        "event_text": EventText.objects.count(),
        "snapshot": DecisionSnapshot.objects.count(),
        "allocation": Allocation.objects.count(),
        "field_edit": FieldEdit.objects.count(),
        "choice": Choice.objects.count(),
        "confirmed": ConfirmedQty.objects.count(),
        "extraction": Extraction.objects.count(),
        "job": Job.objects.count(),
    }


def state(document: Document) -> tuple[dict[str, int], str, int]:
    """The row counts, the document's status and its ``row_version``."""
    now = fresh(document)
    return counts(), now.status, now.row_version


def allocated(po_line: str = "PO-1001#1") -> Fraction:
    return allocated_sums([po_line.split("#")[0]]).get(po_line, Fraction(0))
