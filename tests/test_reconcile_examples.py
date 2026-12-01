"""The contract's hand-solved examples, run through ``reconcile``.

``vendor/contract/examples/example_continuing/example_expected.yaml`` and
``example_crossing/example_expected.yaml`` were written by following RULES.md by hand (their
headers say so), independently of this code. Their expected rules, checks and summaries are
transcribed below (the files are YAML; this repository has no YAML reader). The extraction
results of the continuing example come from its run folder's step files (the ``extraction``
key, JSON); the crossing example's are built from its documents' visible values. The world is
``example_world.yaml``, transcribed.

The steps' ledger and earlier documents are what the caller (WI-010b) would pass: the ledger
after the approvals before the step, and the documents with a smaller seq in review, approved
or held.
"""

import json
from fractions import Fraction
from pathlib import Path
from typing import Final

from mdcontract.enums import ChoiceKind, Route
from mdcontract.extraction import ExtractionResult
from mdcontract.reconcile_result import ReconcileResult
from mdcontract.world import WorldFile

from mda.normalize import FieldEdit, normalize
from mda.reconcile import prior_doc, reconcile
from mda.reconcile_inputs import (
    Choice,
    ConfirmedQty,
    DocContext,
    LedgerView,
    MasterSnapshot,
    PriorDoc,
    RuleConfig,
)
from tests.extraction_builders import extraction, header, line, read, read_ev
from tools.repo_rules.common import REPO_ROOT

EXAMPLES: Final = REPO_ROOT / "vendor" / "contract" / "examples"
SUPPLIER: Final = "2148612345"

EXAMPLE_WORLD: Final[dict[str, object]] = {
    "company": {"biz_no": "1058123456", "name": "예시정밀 주식회사"},
    "partners": [
        {"biz_no": SUPPLIER, "name": "예시금속", "is_customer": False, "is_supplier": True},
        {"biz_no": "3128145678", "name": "예시기계", "is_customer": True, "is_supplier": False},
        {"biz_no": "6098701234", "name": "예시소재", "is_customer": False, "is_supplier": True},
    ],
    "items": [
        {"code": "EX-100", "name": "브래킷", "spec": "SUS304 2T", "base_unit": "EA"},
        {"code": "EX-200", "name": "볼트", "spec": "M6x20", "base_unit": "EA"},
        {"code": "EX-300", "name": "와셔", "spec": "M6", "base_unit": "EA"},
    ],
    "pack_conversions": [
        {"item": "EX-100", "unit": "EA", "per_base": "1"},
        {"item": "EX-100", "unit": "BOX", "per_base": "12"},
        {"item": "EX-200", "unit": "EA", "per_base": "1"},
        {"item": "EX-300", "unit": "EA", "per_base": "1"},
    ],
    "unit_aliases": [
        {"raw": raw, "unit": unit}
        for raw, unit in (
            ("EA", "EA"),
            ("ea", "EA"),
            ("개", "EA"),
            ("PCS", "EA"),
            ("BOX", "BOX"),
            ("박스", "BOX"),
        )
    ],
    "item_aliases": [
        {"partner": SUPPLIER, "partner_code": "SM-77", "item": "EX-100"},
        {"partner": "3128145678", "partner_code": "KM-100", "item": "EX-100"},
    ],
    "price_lists": [
        {
            "partner": "3128145678",
            "item": "EX-100",
            "unit": "EA",
            "unit_price": "1000",
            "valid_from": "2026-01-01",
            "valid_to": "2026-12-31",
        }
    ],
    "tolerances": [
        {"kind": "over", "partner": SUPPLIER, "item": "EX-100", "pct": "10", "abs": None},
        {"kind": "price", "partner": SUPPLIER, "item": None, "pct": "2", "abs": "1000"},
        {"kind": "over", "partner": None, "item": "EX-200", "pct": None, "abs": "5"},
    ],
}


EXAMPLE_ORDERS: Final[list[dict[str, object]]] = [
    # A closed, fully received order: never a candidate.
    {
        "number": "PO-0900",
        "partner": SUPPLIER,
        "order_date": "2026-09-01",
        "closed": True,
        "lines": [
            {
                "line_no": 1,
                "item": "EX-100",
                "unit": "EA",
                "qty": "30",
                "unit_price": "1000",
                "due_date": "2026-09-15",
                "initial_received_qty": "30",
            }
        ],
    }
]


def _order(number: str, date: str, lines: list[tuple[int, str, str, str]]) -> dict[str, object]:
    return {
        "number": number,
        "partner": SUPPLIER,
        "order_date": date,
        "closed": False,
        "lines": [
            {
                "line_no": no,
                "item": item,
                "unit": "EA",
                "qty": qty,
                "unit_price": price,
                "due_date": "2026-11-30",
                "initial_received_qty": "0",
            }
            for no, item, qty, price in lines
        ],
    }


def _master(added: dict[str, object]) -> MasterSnapshot:
    data = EXAMPLE_WORLD | {"purchase_orders": [*EXAMPLE_ORDERS, added]}
    return MasterSnapshot(WorldFile.model_validate(data))


def _extraction_of_step(step: int) -> ExtractionResult:
    path = EXAMPLES / "example_continuing" / "run" / f"step-{step}.json"
    return ExtractionResult.model_validate(
        json.loads(path.read_text(encoding="utf-8"))["extraction"]
    )


def _rules(res: ReconcileResult) -> list[tuple[str | None, str, str, str]]:
    out: list[tuple[str | None, str, str, str]] = [
        (None, r.rule.value, r.result.value, r.basis.value) for r in res.header_rules
    ]
    out += [(r.line_id, r.rule.value, r.result.value, r.basis.value) for r in res.line_rules]
    return out


def _checks(res: ReconcileResult) -> list[str]:
    return [c.result.value for c in res.checks]


def _r8(res: ReconcileResult) -> tuple[str | None, str | None, str | None]:
    found = next(r for r in res.line_rules if r.rule.value == "R8")
    return (found.detail.remaining_before, found.detail.remaining_after, found.detail.excess)


def _r6_po_line(res: ReconcileResult) -> str | None:
    return next(r for r in res.line_rules if r.rule.value == "R6").detail.po_line


def _hdr(*results: tuple[str, str, str]) -> list[tuple[str | None, str, str, str]]:
    return [(None, rule, result, basis) for rule, result, basis in results]


def _ln(*results: tuple[str, str, str]) -> list[tuple[str | None, str, str, str]]:
    return [("p1-1", rule, result, basis) for rule, result, basis in results]


ALL_AUTO_MATCH_HEADER = _hdr(
    ("R1", "MATCH", "auto"),
    ("R2", "MATCH", "auto"),
    ("R3", "MATCH", "auto"),
    ("R4", "MATCH", "auto"),
    ("R10", "MATCH", "auto"),
)

# --- example_continuing ------------------------------------------------------------------------

CONTINUING_MASTER: Final = _master(
    _order("PO-1001", "2026-10-20", [(1, "EX-100", "100", "1000"), (2, "EX-200", "50", "200")])
)
SHA_D4K7Q: Final = "a" * 64  # m2x9p is the same file
SHA_T8W3N: Final = "b" * 64


def _continuing(
    step: int,
    seq: int,
    sha256: str,
    allocated: dict[str, Fraction],
    prior: list[PriorDoc],
    edits: list[tuple[str, str]] | None = None,
    choices: list[Choice] | None = None,
    confirmed: list[ConfirmedQty] | None = None,
) -> ReconcileResult:
    doc = normalize(
        _extraction_of_step(step),
        [FieldEdit(p, v) for p, v in edits or []],
        CONTINUING_MASTER.unit_aliases(),
    )
    return reconcile(
        DocContext(seq=seq, sha256=sha256),
        doc,
        choices or [],
        confirmed or [],
        CONTINUING_MASTER,
        RuleConfig(),
        LedgerView(po_numbers=frozenset({"PO-0900", "PO-1001"}), allocated=allocated),
        prior,
    )


def test_example_continuing_steps_1_to_3_d4k7q() -> None:
    step1 = _continuing(1, 1, SHA_D4K7Q, {}, [])
    expected_lines = _ln(
        ("R5", "MATCH", "auto"),
        ("R6", "MATCH", "auto"),
        ("R7", "MATCH", "auto"),
        ("R8", "MATCH", "auto"),
        ("R9", "MATCH", "auto"),
    )
    assert _rules(step1) == ALL_AUTO_MATCH_HEADER + expected_lines
    assert _r6_po_line(step1) == "PO-1001#1"
    assert _r8(step1) == ("100", "40", "0")
    assert _checks(step1) == ["pass", "pass", "pass", "pass"]
    assert step1.summary.state.value == "clean"
    # 2. edit the note: no rule reads it (K34: a read value fixed is not 확인 필요).
    step2 = _continuing(1, 1, SHA_D4K7Q, {}, [], edits=[("line:p1-1.note", "1차 납품")])
    assert _rules(step2) == _rules(step1)
    assert step2.summary == step1.summary
    # 3. approve: 60 is allocated (the link's qty_base).
    assert [(link.po_line, link.qty_base) for link in step2.links] == [("PO-1001#1", "60")]


def _d4k7q_as_prior() -> PriorDoc:
    doc = normalize(_extraction_of_step(1), [], CONTINUING_MASTER.unit_aliases())
    return prior_doc(SHA_D4K7Q, Route.INBOUND, doc)


def test_example_continuing_step_4_m2x9p_same_file() -> None:
    res = _continuing(4, 2, SHA_D4K7Q, {"PO-1001#1": Fraction(60)}, [_d4k7q_as_prior()])
    assert _rules(res) == _hdr(
        ("R1", "MATCH", "auto"),
        ("R2", "MATCH", "auto"),
        ("R3", "MATCH", "auto"),
        ("R4", "MATCH", "auto"),
        ("R10", "MISMATCH", "auto"),
    ) + _ln(
        ("R5", "MATCH", "auto"),
        ("R6", "MATCH", "auto"),
        ("R7", "MATCH", "auto"),
        ("R8", "MISMATCH", "auto"),
        ("R9", "MATCH", "auto"),
    )
    # R = 100 - 0 - 60 = 40, q = 60, excess 20 > 100 x 10 / 100 = 10
    assert _r8(res) == ("40", "0", "20")
    assert _checks(res) == ["pass", "pass", "pass", "pass"]
    assert res.summary.state.value == "needs_review"


def _t8w3n(choices: list[Choice], confirmed: list[ConfirmedQty]) -> ReconcileResult:
    m2x9p = normalize(_extraction_of_step(4), [], CONTINUING_MASTER.unit_aliases())
    prior = [_d4k7q_as_prior(), prior_doc(SHA_D4K7Q, Route.INBOUND, m2x9p)]
    return _continuing(
        6, 3, SHA_T8W3N, {"PO-1001#1": Fraction(60)}, prior, choices=choices, confirmed=confirmed
    )


def test_example_continuing_step_6_t8w3n() -> None:
    res = _t8w3n([], [])
    assert _rules(res) == _hdr(
        ("R1", "MATCH", "auto"),
        ("R2", "MATCH", "auto"),
        ("R3", "HUMAN", "auto"),
        ("R4", "NA", "auto"),
        ("R10", "MATCH", "auto"),
    ) + _ln(
        ("R5", "MATCH", "auto"),
        ("R6", "NA", "auto"),
        ("R7", "NA", "auto"),
        ("R8", "NA", "auto"),
        ("R9", "NA", "auto"),
    )
    assert "PO-1001" in (res.header_rules[2].detail.candidates or [])
    assert _checks(res) == ["na", "pass", "pass", "pass"]
    assert res.summary.state.value == "blocked"


def test_example_continuing_steps_7_and_8_t8w3n() -> None:
    choice = [Choice(ChoiceKind.PO, "doc", "PO-1001")]
    step7 = _t8w3n(choice, [])
    expected = _hdr(
        ("R1", "MATCH", "auto"),
        ("R2", "MATCH", "auto"),
        ("R3", "MATCH", "human"),
        ("R4", "MATCH", "auto"),
        ("R10", "MATCH", "auto"),
    ) + _ln(
        ("R5", "MATCH", "auto"),
        ("R6", "MATCH", "auto"),
        ("R7", "MATCH", "auto"),
        ("R8", "NA", "auto"),
        ("R9", "MATCH", "auto"),
    )
    assert _rules(step7) == expected
    assert _checks(step7) == ["na", "pass", "pass", "pass"]
    assert step7.summary.state.value == "blocked"  # confirmed quantity still empty
    step8 = _t8w3n(choice, [ConfirmedQty("p1-1", 40)])
    assert _rules(step8) == expected
    assert step8.summary.state.value == "needs_review"
    # 9. approve: 40 allocated.
    assert [(link.po_line, link.qty_base) for link in step8.links] == [("PO-1001#1", "40")]


# --- example_crossing --------------------------------------------------------------------------

CROSSING_MASTER: Final = _master(_order("PO-3001", "2026-10-28", [(1, "EX-100", "100", "1000")]))
SHA_A, SHA_B = "c" * 64, "d" * 64


def _crossing_doc(number: str, date: str) -> ExtractionResult:
    return extraction(
        header(doc_number=read(number), issue_date=read(date), po_number=read("PO-3001")),
        [line(qty=read("60"), unit_price=read_ev("1000", "1,000"))],
    )


A_DOC = _crossing_doc("TS-2611-11", "2026-11-14")
B_DOC = _crossing_doc("TS-2611-12", "2026-11-15")


def _crossing(
    result: ExtractionResult,
    seq: int,
    sha256: str,
    allocated: dict[str, Fraction],
    prior: list[PriorDoc],
) -> ReconcileResult:
    return reconcile(
        DocContext(seq=seq, sha256=sha256),
        normalize(result, [], CROSSING_MASTER.unit_aliases()),
        [],
        [],
        CROSSING_MASTER,
        RuleConfig(),
        LedgerView(po_numbers=frozenset({"PO-0900", "PO-3001"}), allocated=allocated),
        prior,
    )


def test_example_crossing() -> None:
    a_prior = prior_doc(SHA_A, Route.INBOUND, normalize(A_DOC, [], CROSSING_MASTER.unit_aliases()))
    step1 = _crossing(A_DOC, 1, SHA_A, {}, [])
    step2 = _crossing(B_DOC, 2, SHA_B, {}, [a_prior])
    for res in (step1, step2):
        assert _rules(res)[:5] == ALL_AUTO_MATCH_HEADER
        assert _r8(res) == ("100", "40", "0")
        assert res.summary.state.value == "clean"
    # 3. approve A: its inputs did not change, so neither did its digest.
    assert _crossing(A_DOC, 1, SHA_A, {}, []).digest == step1.digest
    # 4. B after A's 60: R = 40, q = 60, excess 20 > 10: MISMATCH, needs_review.
    step4 = _crossing(B_DOC, 2, SHA_B, {"PO-3001#1": Fraction(60)}, [a_prior])
    assert next(r for r in step4.line_rules if r.rule.value == "R8").result.value == "MISMATCH"
    assert _r8(step4) == ("40", "0", "20")
    assert step4.summary.state.value == "needs_review"
    assert step4.digest != step2.digest
    assert Path(EXAMPLES / "example_crossing" / "example_expected.yaml").is_file()
