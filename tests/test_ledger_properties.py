"""T-APR 14 (Hypothesis; invariants only, nothing computed by ``reconcile`` as the answer):
approval requests repeated any number of times allocate once, and after an approval or a
hold, edits, choices, confirmed quantities and re-reads in any order are all refused.

``app_db`` is one database per test, not per example, so every example makes a document of
its own (its own number and page) against one large order line, and checks that document
and the line's sum moving by its own allocation.
"""

from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from mdcontract.enums import ChoiceKind

from mda.jobs import RereadRefused, reread
from mda.ledger import AlreadyApproved, Approved, Held, approve
from mda.master import load_master
from mda.models import Allocation, Document
from mda.review_inputs import review_view
from mda.review_writes import WriteRefused, write_choice, write_confirmed_qty, write_field_edit
from tests.ledger_builders import (
    ACTOR,
    REASON,
    allocated,
    approve_now,
    hold_now,
    initial,
    note,
    read_note,
    state,
)
from tests.reconcile_builders import world

PROPERTY: Final = settings(
    deadline=None,
    derandomize=True,
    database=None,
    max_examples=25,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)

_numbers = iter(range(1, 10**6))

# How a repeated approval request is sent: the first screen again, a screen opened now, or
# values that are all wrong (K9: already_approved before any of them is looked at).
REPEATS = st.lists(st.sampled_from(["same", "fresh", "wrong"]), min_size=1, max_size=6)


@PROPERTY
@given(repeats=REPEATS)
def test_tapr14_repeated_approvals_allocate_once(app_db: Path, repeats: list[str]) -> None:
    if not Document.objects.exists():
        load_master(world(), initial(qty="1000000"))
    before = allocated()
    document = read_note(note(60, f"TS-P14-{next(_numbers)}"))
    first = review_view(document.pk)
    assert first.digest is not None
    assert isinstance(approve(document.pk, first.row_version, first.digest, None, ACTOR), Approved)
    after_first = state(document)
    for how in repeats:
        if how == "same":
            result = approve(document.pk, first.row_version, first.digest, None, ACTOR)
        elif how == "fresh":
            result = approve_now(document, REASON)
        else:
            result = approve(document.pk, -1, "", " ", ACTOR)
        assert result == AlreadyApproved()
    assert state(document) == after_first
    assert list(
        Allocation.objects.filter(document=document).values_list("line_id", "qty_base")
    ) == [("p1-1", "60")]
    assert allocated() - before == Fraction(60)


WRITE_KINDS = ["edit_qty", "edit_note", "choose_po", "choose_item", "confirm", "reread"]


def _attempt(document: Document, kind: str, n: int) -> Callable[[], object]:
    match kind:
        case "edit_qty":
            return lambda: write_field_edit(
                document.pk, "line:p1-1.qty", str(n), extraction_version=1, actor=ACTOR
            )
        case "edit_note":
            return lambda: write_field_edit(
                document.pk, "header.note", f"메모 {n}", extraction_version=1, actor=ACTOR
            )
        case "choose_po":
            return lambda: write_choice(
                document.pk, ChoiceKind.PO, "doc", "PO-1001", extraction_version=1, actor=ACTOR
            )
        case "choose_item":
            return lambda: write_choice(
                document.pk, ChoiceKind.ITEM, "p1-1", "EX-100", extraction_version=1, actor=ACTOR
            )
        case "confirm":
            return lambda: write_confirmed_qty(
                document.pk, "p1-1", n, extraction_version=1, actor=ACTOR
            )
        case _:
            return lambda: reread(document.pk, actor=ACTOR, reason="다시")


@PROPERTY
@given(
    hold_it=st.booleans(),
    writes=st.lists(
        st.tuples(st.sampled_from(WRITE_KINDS), st.integers(min_value=0, max_value=200)),
        min_size=1,
        max_size=8,
    ),
)
def test_tapr14_writes_after_a_decision_are_all_refused(
    app_db: Path, hold_it: bool, writes: list[tuple[str, int]]
) -> None:
    if not Document.objects.exists():
        load_master(world(), initial(qty="1000000"))
    document = read_note(note(60, f"TS-P14W-{next(_numbers)}"))
    if hold_it:
        assert isinstance(hold_now(document), Held)
    else:
        assert isinstance(approve_now(document), Approved)
    decided = state(document)
    view = review_view(document.pk)
    status = "held" if hold_it else "approved"
    for kind, n in writes:
        refused = RereadRefused if kind == "reread" else WriteRefused
        # Refused for the document's status, not for anything in the request.
        with pytest.raises(refused, match=status):
            _attempt(document, kind, n)()
    assert state(document) == decided
    assert review_view(document.pk) == view
