"""The decision digest and the input hashes (RULES.md 5.6, 5.7, 5.8): G2 (T-GATE 2), the hash
part of T-NORM 7, and long numbers under Python's lowest integer digit limit.

G2: with the inputs fixed, 100 runs give one digest; shuffling what has no meaning (master
rows, the order of mappings, earlier documents, choices of different (kind, target)) gives the
same digest, in this process and in others with other hash seeds.
"""

import os
import random
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from fractions import Fraction

import pytest
from mdcontract.enums import ChoiceKind, Route, RuleId, RuleResult
from mdcontract.reconcile_result import ReconcileResult
from mdcontract.world import WorldFile

from mda.normalize import FieldEdit, normalize
from mda.reconcile import RATIONAL_MAX_DIGITS, prior_doc, reconcile
from mda.reconcile_inputs import (
    Choice,
    ConfirmedQty,
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    RuleConfig,
)
from tests.extraction_builders import read_ev
from tests.reconcile_builders import (
    MASTER,
    OUTBOUND,
    SHA_1,
    SHA_2,
    SHA_3,
    customer_order,
    delivery,
    doc_of,
    full_ledger,
    line_rule,
    outbound_world,
    priced_line,
    run,
    world,
)
from tools.repo_rules.common import REPO_ROOT

PO, PO_LINE, UNIT = ChoiceKind.PO, ChoiceKind.PO_LINE, ChoiceKind.UNIT

# --- G2 ----------------------------------------------------------------------------------------

G2_LINES = [
    priced_line("30", "1000", index=1),
    priced_line("10", "2000", page=2, index=1, code="EX-200", unit="SET"),
]
G2_EXTRACTION = delivery(
    G2_LINES,
    supply_amount=read_ev("50000", "50,000"),
    tax_amount=read_ev("5000", "5,000"),
    total_amount=read_ev("55000", "55,000"),
)
G2_EDITS = [("line:p1-1.qty", "31"), ("line:p1-1.qty", "30")]
G2_CHOICES = [
    (PO, "doc", "PO-3"),
    (PO_LINE, "p1-1", "PO-3#1"),
    (PO, "doc", "PO-1"),
    (UNIT, "p2-1", "EA"),
    (PO_LINE, "p1-1", "PO-1#1"),
]
G2_CONFIRMED = [("p1-1", 29), ("p2-1", 9), ("p1-1", 30)]
G2_ALLOCATED = {"PO-1#1": Fraction(40), "PO-1#2": Fraction(5), "PO-3#1": Fraction(12)}


def g2_prior() -> list[PriorDoc]:
    return [
        PriorDoc(sha256=SHA_3),
        prior_doc(SHA_2, Route.INBOUND, doc_of(delivery())),
        prior_doc("4" * 64, Route.OUTBOUND, doc_of(delivery())),
    ]


def g2_result(
    master: MasterSnapshot = MASTER,
    allocated: Mapping[str, Fraction] = G2_ALLOCATED,
    po_numbers: Sequence[str] = ("PO-1", "PO-2", "PO-3"),
    prior: Sequence[PriorDoc] | None = None,
    choices: Sequence[tuple[ChoiceKind, str, str]] = G2_CHOICES,
) -> ReconcileResult:
    doc = normalize(G2_EXTRACTION, [FieldEdit(p, v) for p, v in G2_EDITS], master.unit_aliases())
    return reconcile(
        DocContext(seq=7, sha256=SHA_1),
        doc,
        [Choice(kind, target, value) for kind, target, value in choices],
        [ConfirmedQty(line_id, qty) for line_id, qty in G2_CONFIRMED],
        master,
        RuleConfig(),
        LedgerView(po_numbers=frozenset(po_numbers), allocated=dict(allocated)),
        g2_prior() if prior is None else list(prior),
    )


def g2_digest() -> str:
    """For the subprocesses below."""
    return g2_result().digest


def g2_outbound(
    master: MasterSnapshot = OUTBOUND,
    prior: Sequence[PriorDoc] | None = None,
    choices: Sequence[tuple[ChoiceKind, str, str]] | None = None,
) -> ReconcileResult:
    """A customer's purchase order whose rules read the aliases, the price lists, choices and
    earlier documents."""
    return run(
        customer_order(
            [
                priced_line("30", "1000", index=1, code="KM-100"),
                priced_line("10", "2100", page=2, index=1, code="EX-200", unit="SET"),
            ]
        ),
        choices=G2_OUTBOUND_CHOICES if choices is None else choices,
        confirmed=[("p1-1", 29)],
        master=master,
        prior=g2_outbound_prior() if prior is None else prior,
    )


G2_OUTBOUND_CHOICES = [
    (UNIT, "p2-1", "EA"),
    (PO, "doc", "PO-1"),
    (PO_LINE, "p1-1", "PO-1#1"),
]


def g2_outbound_prior() -> list[PriorDoc]:
    return [
        PriorDoc(sha256=SHA_3),
        prior_doc(SHA_2, Route.OUTBOUND, doc_of(customer_order())),
        prior_doc("4" * 64, Route.INBOUND, doc_of(delivery())),
    ]


def g2_outbound_digest() -> str:
    return g2_outbound().digest


def _shuffled_master(seed: int, source: WorldFile | None = None) -> MasterSnapshot:
    rng = random.Random(seed)
    data = (world() if source is None else source).model_dump()
    for key in (
        "partners",
        "items",
        "pack_conversions",
        "unit_aliases",
        "item_aliases",
        "price_lists",
        "purchase_orders",
        "tolerances",
    ):
        rng.shuffle(data[key])
    for order in data["purchase_orders"]:
        rng.shuffle(order["lines"])
    return MasterSnapshot(WorldFile.model_validate(data))


def test_g2_one_digest_in_100_runs() -> None:
    first = g2_result()
    # The fixed inputs exercise links, choices, confirmed quantities and R10.
    assert [link.line_id for link in first.links] == ["p1-1", "p2-1"]
    assert [rule.basis.value for rule in first.header_rules] == [
        "auto",
        "auto",
        "human",
        "auto",
        "auto",
    ]
    assert first.summary.state.value == "needs_review"  # p2-1: confirmed 9, q 10
    digests = {g2_result().digest for _ in range(100)}
    assert digests == {first.digest}
    assert {g2_result().model_dump_json() for _ in range(10)} == {first.model_dump_json()}


def test_g2_outbound_one_digest_in_100_runs() -> None:
    first = g2_outbound()
    # S10 finds the earlier order, S9 both price list rows (2,100 against 2,000: MISMATCH).
    assert first.header_rules[-1].result is RuleResult.HUMAN
    assert [line_rule(first, RuleId.S9, line_id).result for line_id in ("p1-1", "p2-1")] == [
        RuleResult.MATCH,
        RuleResult.MISMATCH,
    ]
    assert {g2_outbound().digest for _ in range(100)} == {first.digest}
    assert {g2_outbound().model_dump_json() for _ in range(10)} == {first.model_dump_json()}


@pytest.mark.parametrize("seed", range(5))
def test_g2_outbound_meaningless_orders_do_not_change_the_digest(seed: int) -> None:
    rng = random.Random(seed)
    prior = g2_outbound_prior()
    rng.shuffle(prior)
    choices = list(G2_OUTBOUND_CHOICES)  # one per (kind, target): any order means the same
    rng.shuffle(choices)
    got = g2_outbound(_shuffled_master(seed, outbound_world()), prior, choices)
    assert got.model_dump_json() == g2_outbound().model_dump_json()


@pytest.mark.parametrize("seed", range(5))
def test_g2_meaningless_orders_do_not_change_the_digest(seed: int) -> None:
    rng = random.Random(seed)
    expected = g2_result()
    allocated = list(G2_ALLOCATED.items())
    rng.shuffle(allocated)
    numbers = ["PO-3", "PO-1", "PO-2"]
    rng.shuffle(numbers)
    prior = g2_prior()
    rng.shuffle(prior)
    # Choices of different (kind, target) may come in any relative order; within one
    # (kind, target) the order is kept (the last one is in effect).
    choices = [G2_CHOICES[3], G2_CHOICES[0], G2_CHOICES[1], G2_CHOICES[2], G2_CHOICES[4]]
    got = g2_result(_shuffled_master(seed), dict(allocated), numbers, prior, choices)
    assert got.digest == expected.digest
    assert got.model_dump_json() == expected.model_dump_json()


def test_g2_reversed_mappings_do_not_change_the_digest() -> None:
    # The insertion order of the mappings (ledger sums, unit aliases) is reversed outright.
    data = world().model_dump()
    data["unit_aliases"].reverse()
    reversed_master = MasterSnapshot(WorldFile.model_validate(data))
    allocated = dict(reversed(list(G2_ALLOCATED.items())))
    got = g2_result(reversed_master, allocated)
    assert got.digest == g2_result().digest


@pytest.mark.parametrize("seed", ["0", "1", "12345"])
def test_g2_same_digest_in_other_processes(seed: str) -> None:
    env = dict(os.environ) | {"PYTHONHASHSEED": seed}
    script = (
        "from tests.test_reconcile_digest import g2_digest, g2_outbound_digest; "
        "print(g2_digest(), g2_outbound_digest())"
    )
    out = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.split() == [g2_result().digest, g2_outbound().digest]


# --- what each input hash covers -----------------------------------------------------------------


def _hashes(res: ReconcileResult) -> dict[str, str]:
    return res.input_hashes.model_dump()


def _changed(left: ReconcileResult, right: ReconcileResult) -> set[str]:
    a, b = _hashes(left), _hashes(right)
    return {key for key in a if a[key] != b[key]}


def test_each_input_has_its_own_hash() -> None:
    base = run()
    master = MasterSnapshot(world(tolerances=[]))
    cases = {
        "ctx": run(seq=2),
        "doc": run(edits=[("header.delivery_place", "2공장")]),
        "choices": run(choices=[(PO, "doc", "PO-1")]),
        "confirmed": run(confirmed=[("p1-1", 60)]),
        "master": run(master=master),
        "ledger": run(ledger=full_ledger(allocated={"PO-2#1": Fraction(1)})),
        "prior": run(prior=[PriorDoc(sha256=SHA_3)]),
    }
    for key, other in cases.items():
        assert _changed(base, other) == {key}, key
        assert other.digest != base.digest
    rules = reconcile(
        DocContext(seq=1, sha256=SHA_1),
        doc_of(delivery()),
        [],
        [],
        MASTER,
        RuleConfig(version="other rules"),
        full_ledger(),
        [],
    )
    assert _changed(base, rules) == {"rules"}


def test_5_8_remaining_quantity_changes_the_digest_with_the_same_judgment() -> None:
    # Another document's 10 EA allocated to PO-1#1: R8 stays MATCH, the detail and the
    # ledger hash change, so does the digest (a stale screen is refused, G4 in WI-011).
    before = run()
    after = run(ledger=full_ledger(allocated={"PO-1#1": Fraction(10)}))
    assert line_rule(before, RuleId.R8).result is line_rule(after, RuleId.R8).result
    assert line_rule(after, RuleId.R8).detail.remaining_before == "90"
    assert before.digest != after.digest


def test_zero_ledger_sum_is_the_same_as_none() -> None:
    assert run(ledger=full_ledger(allocated={"PO-1#1": Fraction(0)})).digest == run().digest


def test_choices_hash_is_what_is_in_effect() -> None:
    one = run(choices=[(PO, "doc", "PO-1")])
    two = run(choices=[(PO, "doc", "PO-3"), (PO, "doc", "PO-1")])
    assert one.digest == two.digest
    assert run(confirmed=[("p1-1", 5), ("p1-1", 60)]).digest == run(confirmed=[("p1-1", 60)]).digest


# --- T-NORM 7: the person's text is in the input hash ---------------------------------------------


def test_t_norm_7_editing_a_field_twice_changes_the_input_hash() -> None:
    model_only = run()
    first = run(edits=[("line:p1-1.qty", "50")])
    second = run(edits=[("line:p1-1.qty", "50"), ("line:p1-1.qty", "1,070")])
    hashes = {res.input_hashes.doc for res in (model_only, first, second)}
    assert len(hashes) == 3
    # The last edit is the one in use: the same content as editing once to it.
    assert second.input_hashes.doc == run(edits=[("line:p1-1.qty", "1,070")]).input_hashes.doc


def test_t_norm_7_same_value_written_differently_is_another_input() -> None:
    plain = run(edits=[("line:p1-1.qty", "60")])
    zeros = run(edits=[("line:p1-1.qty", "60.0")])
    assert line_rule(plain, RuleId.R8) == line_rule(zeros, RuleId.R8)
    assert plain.input_hashes.doc != zeros.input_hashes.doc
    # The model read 60 too, but a person's value is another input (its source and text).
    assert plain.input_hashes.doc != run().input_hashes.doc


# --- long numbers ---------------------------------------------------------------------------------


@pytest.fixture
def lowest_int_digit_limit() -> Iterator[None]:
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.str_digits_check_threshold)  # 640
    try:
        yield
    finally:
        sys.set_int_max_str_digits(before)


@pytest.mark.usefixtures("lowest_int_digit_limit")
def test_long_decimal_parts_reconcile_under_the_lowest_digit_limit() -> None:
    assert sys.get_int_max_str_digits() == 640
    tiny = "0" * 699 + "1"  # 10 to the power -700
    qty, unit_price = "60." + tiny, "1000." + tiny
    line_ = priced_line(
        qty, unit_price, qty=read_ev(qty, qty), unit_price=read_ev(unit_price, unit_price)
    )
    res = run(delivery([line_]))
    r8 = line_rule(res, RuleId.R8)
    # q = 60 + 10^-700 <= R = 100: MATCH. 100 - q = 40 - 10^-700 = 39.(700 nines).
    assert (r8.result, r8.detail.remaining_after) == (RuleResult.MATCH, "39." + "9" * 700)
    r9 = line_rule(res, RuleId.R9)
    # Difference 10^-700 per EA: inside pct 2 and abs 1,000 (A's price row): WITHIN. The
    # document's unit price has a 701-digit denominator, more than RATIONAL_MAX_DIGITS (500):
    # that detail is left out, the result is not.
    assert r9.result is RuleResult.WITHIN
    assert r9.detail.unit_price_base is None
    assert r9.detail.ref_unit_price_base is not None
    assert (res.links[0].confirmed_qty, res.links[0].qty_base) == (qty, qty)
    assert len(res.digest) == 64
    assert run(delivery([line_])).digest == res.digest


def long_number_result() -> ReconcileResult:
    """A document whose quantity and unit price have 700-digit decimal parts (for the
    subprocesses below)."""
    tiny = "0" * 699 + "1"  # 10 to the power -700
    qty, unit_price = "60." + tiny, "1000." + tiny
    line_ = priced_line(
        qty, unit_price, qty=read_ev(qty, qty), unit_price=read_ev(unit_price, unit_price)
    )
    return run(delivery([line_]))


def test_same_result_under_any_integer_digit_limit() -> None:
    # 5.6: the same input content gives the same bytes, whatever the interpreter's integer
    # string limit: 640 (the lowest), 4300 (the default) and 0 (no limit).
    script = (
        "from tests.test_reconcile_digest import long_number_result as f; "
        "print(f().model_dump_json())"
    )
    outputs: dict[str, str] = {}
    for limit in ("640", "4300", "0"):
        env = dict(os.environ) | {"PYTHONINTMAXSTRDIGITS": limit}
        out = subprocess.run(
            [sys.executable, "-c", script],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs[limit] = out.stdout.strip()
    here = long_number_result()
    assert set(outputs.values()) == {here.model_dump_json()}
    assert line_rule(here, RuleId.R9).detail.unit_price_base is None


@pytest.mark.parametrize(
    ("zeros", "kept"),
    [
        (498, True),  # 0.(498 zeros)1 = 1 / 10^499: a 500-digit denominator is written
        (499, False),  # 1 / 10^500: a 501-digit denominator is left out
    ],
)
def test_rational_detail_bound_is_a_fixed_number_of_digits(zeros: int, kept: bool) -> None:
    unit_price = "0." + "0" * zeros + "1"
    res = run(delivery([priced_line("60", unit_price)]))
    r9 = line_rule(res, RuleId.R9)
    assert r9.result is RuleResult.MISMATCH  # far from 1,000 per EA
    assert (r9.detail.unit_price_base is not None) is kept
    assert r9.detail.ref_unit_price_base is not None
    assert RATIONAL_MAX_DIGITS == 500


@pytest.mark.parametrize(
    ("zeros", "kept"),
    [
        # 1000.(495 zeros)1 = (1000 x 10^496 + 1) / 10^496: a 500-digit numerator (and a
        # 497-digit denominator) is written
        (495, True),
        # 1000.(496 zeros)1 = (1000 x 10^497 + 1) / 10^497: a 501-digit numerator is left out,
        # although the denominator has 498 digits only
        (496, False),
    ],
)
def test_rational_detail_bound_counts_the_numerator_too(zeros: int, kept: bool) -> None:
    unit_price = "1000." + "0" * zeros + "1"
    res = run(delivery([priced_line("60", unit_price)]))
    r9 = line_rule(res, RuleId.R9)
    # Difference 10^-(zeros + 1) per EA: inside A's price row (pct 2, abs 1,000): WITHIN.
    assert r9.result is RuleResult.WITHIN
    assert (r9.detail.unit_price_base is not None) is kept
    assert r9.detail.ref_unit_price_base is not None
