"""One inbound and one outbound reconciliation whose inputs and hashes are written down here.

An approved or held document's ``DecisionSnapshot`` holds a result, its ``input_hashes`` and
its ``digest``. ``mda.review_inputs.decision_result`` computes the digest of the stored content
again and refuses the document when it differs, a review screen's digest is compared with a new
one at approval (5.8), and ``master_version`` is compared at every read. So a change of the
canonical serialization (a key's name, how a number is written, a column more or less) makes
stored records and open screens disagree with the code, while every test that compares two
results of the same code still passes. These constants show such a change.

The inbound constants are the output of the code before the outbound rules (main ``458224b``),
the outbound ones that of the code that brought them. They say that the bytes are the same,
not that the judgments are right: the expected judgments, worked out by hand from RULES.md,
are in the other ``test_reconcile_*`` files. When one of these fails, find out what changed and
what it does to stored snapshots before writing a new value.

The inputs are text of their own, not the builders' values, so a changed builder does not
change them. ``RuleConfig`` names a version literally for the same reason: a new contract
version changes ``input_hashes.rules`` as it should, but nothing here.
"""

import json
from fractions import Fraction
from typing import Final

from mdcontract.enums import ChoiceKind, Route
from mdcontract.extraction import HEADER_FIELDS, LINE_FIELDS, ExtractionResult
from mdcontract.reconcile_result import ReconcileResult
from mdcontract.world import WorldFile
from pydantic import JsonValue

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

WORLD: Final = """
{
  "company": {"biz_no": "1058123456", "name": "예시정밀 주식회사"},
  "partners": [
    {"biz_no": "2148612345", "name": "예시금속", "is_customer": false, "is_supplier": true},
    {"biz_no": "6098701234", "name": "예시소재", "is_customer": false, "is_supplier": true},
    {"biz_no": "3128145678", "name": "예시기계", "is_customer": true, "is_supplier": false},
    {"biz_no": "5038691727", "name": "예시설비", "is_customer": true, "is_supplier": false}
  ],
  "items": [
    {"code": "EX-100", "name": "브래킷", "spec": "SUS304 2T", "base_unit": "EA"},
    {"code": "EX-200", "name": "볼트", "spec": "M6x20", "base_unit": "EA"},
    {"code": "EX-300", "name": "와셔", "spec": "M6", "base_unit": "EA"}
  ],
  "pack_conversions": [
    {"item": "EX-100", "unit": "EA", "per_base": "1"},
    {"item": "EX-100", "unit": "BOX", "per_base": "12"},
    {"item": "EX-200", "unit": "EA", "per_base": "1"},
    {"item": "EX-300", "unit": "EA", "per_base": "1"}
  ],
  "unit_aliases": [
    {"raw": "EA", "unit": "EA"},
    {"raw": "ea", "unit": "EA"},
    {"raw": "개", "unit": "EA"},
    {"raw": "PCS", "unit": "EA"},
    {"raw": "BOX", "unit": "BOX"},
    {"raw": "박스", "unit": "BOX"}
  ],
  "item_aliases": [
    {"partner": "2148612345", "partner_code": "SM-77", "item": "EX-100"},
    {"partner": "3128145678", "partner_code": "KM-100", "item": "EX-100"},
    {"partner": "5038691727", "partner_code": "KM-100", "item": "EX-200"},
    {"partner": "5038691727", "partner_code": "KM-200", "item": "EX-200"}
  ],
  "price_lists": [
    {"partner": "3128145678", "item": "EX-100", "unit": "BOX", "unit_price": "10800",
      "valid_from": "2026-01-01", "valid_to": "2026-06-30"},
    {"partner": "3128145678", "item": "EX-100", "unit": "EA", "unit_price": "1000",
      "valid_from": "2026-07-01", "valid_to": "2026-12-31"},
    {"partner": "3128145678", "item": "EX-200", "unit": "EA", "unit_price": "2000",
      "valid_from": "2026-01-01", "valid_to": "2026-12-31"},
    {"partner": "5038691727", "item": "EX-100", "unit": "BOX", "unit_price": "10000",
      "valid_from": "2026-01-01", "valid_to": "2026-12-31"}
  ],
  "purchase_orders": [
    {"number": "PO-1", "partner": "2148612345", "order_date": "2026-10-01", "closed": false,
      "lines": [
        {"line_no": 1, "item": "EX-100", "unit": "EA", "qty": "100", "unit_price": "1000",
          "due_date": "2026-11-30", "initial_received_qty": "0"},
        {"line_no": 2, "item": "EX-200", "unit": "EA", "qty": "50", "unit_price": "2000",
          "due_date": "2026-11-30", "initial_received_qty": "0"}
      ]}
  ],
  "tolerances": [
    {"kind": "over", "partner": "2148612345", "item": "EX-100", "pct": "10", "abs": null},
    {"kind": "price", "partner": "2148612345", "item": null, "pct": "2", "abs": "1000"},
    {"kind": "price", "partner": "3128145678", "item": "EX-100", "pct": "2", "abs": null}
  ]
}
"""

# A field is [status, value, evidence_text, page, bbox].
NOTE: Final = """
{
  "doc_type": "delivery_note",
  "header": {
    "doc_number": ["read", "TS-2611-06", "TS-2611-06", 1, [100, 200, 300, 240]],
    "issue_date": ["read", "2026-11-13", "2026-11-13", 1, null],
    "supplier_name": ["read", "예시금속", "예시금속", 1, null],
    "supplier_biz_no": ["read", "214-86-12345", "214-86-12345", 1, null],
    "buyer_name": ["read", "예시정밀 주식회사", "예시정밀 주식회사", 1, null],
    "buyer_biz_no": ["read", "105-81-23456", "105-81-23456", 1, null],
    "po_number": ["read", "PO-1", "PO-1", 1, null],
    "due_date": ["absent", null, null, null, null],
    "delivery_place": ["absent", null, null, null, null],
    "supply_amount": ["read", "60000", "60,000", 1, null],
    "tax_amount": ["read", "6000", "6,000", 1, null],
    "total_amount": ["read", "66000", "66,000", 1, null]
  },
  "lines": [
    {
      "line_id": "p1-1",
      "page": 1,
      "item_code": ["read", "EX-100", "EX-100", 1, null],
      "item_name": ["read", "브래킷", "브래킷", 1, null],
      "spec": ["read", "SUS304 2T", "SUS304 2T", 1, null],
      "unit": ["read", "개", "개", 1, null],
      "qty": ["read", "60", "60", 1, null],
      "unit_price": ["read", "1016", "1016", 1, null],
      "amount": ["read", "60960", "60960", 1, null],
      "note": ["unreadable", null, null, 1, null]
    },
    {
      "line_id": "p1-2",
      "page": 1,
      "item_code": ["read", "SM-77", "SM-77", 1, null],
      "item_name": ["read", "브래킷", "브래킷", 1, null],
      "spec": ["read", "SUS304 2T", "SUS304 2T", 1, null],
      "unit": ["read", "SET", "SET", 1, null],
      "qty": ["read", "2", "2", 1, null],
      "unit_price": ["read", "24000", "24000", 1, null],
      "amount": ["read", "48000", "48000", 1, null],
      "note": ["absent", null, null, null, null]
    }
  ]
}
"""

ORDER: Final = """
{
  "doc_type": "purchase_order",
  "header": {
    "doc_number": ["read", "KO-1", "KO-1", 1, null],
    "issue_date": ["read", "2026-11-13", "2026-11-13", 1, null],
    "supplier_name": ["read", "예시정밀 주식회사", "예시정밀 주식회사", 1, null],
    "supplier_biz_no": ["read", "1058123456", "1058123456", 1, null],
    "buyer_name": ["read", "예시기계", "예시기계", 1, null],
    "buyer_biz_no": ["read", "3128145678", "3128145678", 1, null],
    "po_number": ["read", "KO-1", "KO-1", 1, null],
    "due_date": ["read", "2026-12-01", "2026-12-01", 1, null],
    "delivery_place": ["absent", null, null, null, null],
    "supply_amount": ["read", "60000", "60,000", 1, null],
    "tax_amount": ["read", "6000", "6,000", 1, null],
    "total_amount": ["read", "66000", "66,000", 1, null]
  },
  "lines": [
    {
      "line_id": "p1-1",
      "page": 1,
      "item_code": ["read", "KM-100", "KM-100", 1, null],
      "item_name": ["read", "브래킷", "브래킷", 1, null],
      "spec": ["read", "SUS304 2T", "SUS304 2T", 1, null],
      "unit": ["read", "박스", "박스", 1, null],
      "qty": ["read", "5", "5", 1, null],
      "unit_price": ["read", "12240", "12240", 1, null],
      "amount": ["read", "61200", "61200", 1, null],
      "note": ["absent", null, null, null, null]
    },
    {
      "line_id": "p1-2",
      "page": 1,
      "item_code": ["read", "ex-200", "ex-200", 1, null],
      "item_name": ["read", "브래킷", "브래킷", 1, null],
      "spec": ["read", "SUS304 2T", "SUS304 2T", 1, null],
      "unit": ["read", "EA", "EA", 1, null],
      "qty": ["read", "10", "10", 1, null],
      "unit_price": ["read", "2000", "2000", 1, null],
      "amount": ["read", "20000", "20000", 1, null],
      "note": ["absent", null, null, null, null]
    }
  ]
}
"""

INBOUND_DIGEST: Final = "066cf544868144480c270af22631cac11120364cd844783014148fbe0a9e5508"
INBOUND_HASHES: Final = {
    "ctx": "366a261f9e9c3c2d0186d19cf749ba79fb38ac15a40f0b667416a5e7920d6a56",
    "doc": "455361e29bb7775f76a587ebc7353e85e3754433d79d92391a4a84e59178ab39",
    "choices": "c153878aa6fbb2df3b862091a40754e68cfbb94bc8fa23b230f8e47a3e6b7511",
    "confirmed": "4ce9711d9a9b1c0fb1abc62947b094d1b27100befc66f29f26fa96af15b0fffe",
    "master": "78cf1738a177919d63d33583f2139678da5fd66278e35c595c42e18cfb11d299",
    "rules": "e21eb1212cd4cfd1086eb5005d4883fd7d1d1587bbf9922f8c341e6bd172e214",
    "ledger": "37d63598c47d7dd114ffe67738b8dfdce4b05a93514f510d8d3d76a9d129ba79",
    "prior": "c649adb6880094cdf2cae6c6994d7d957cfec8e9ed9ac991794f8ea8e1633330",
}
OUTBOUND_DIGEST: Final = "aff07aa8c8e62567e114cd8a089c447799b7700c1b7620abda01ee5f27c76876"
OUTBOUND_HASHES: Final = {
    "ctx": "366a261f9e9c3c2d0186d19cf749ba79fb38ac15a40f0b667416a5e7920d6a56",
    "doc": "da02077a09216252a9edf9c5eac13251a45dffae362f9d77e0b0b0d8f15f6cf2",
    "choices": "c153878aa6fbb2df3b862091a40754e68cfbb94bc8fa23b230f8e47a3e6b7511",
    "confirmed": "4ce9711d9a9b1c0fb1abc62947b094d1b27100befc66f29f26fa96af15b0fffe",
    "master": "78cf1738a177919d63d33583f2139678da5fd66278e35c595c42e18cfb11d299",
    "rules": "e21eb1212cd4cfd1086eb5005d4883fd7d1d1587bbf9922f8c341e6bd172e214",
    "ledger": "37d63598c47d7dd114ffe67738b8dfdce4b05a93514f510d8d3d76a9d129ba79",
    "prior": "d0a3996d3ac53357f34bdf1db5a0419cf675cecf0938e24e08f2cd5153e91430",
}


def _field(cell: JsonValue) -> JsonValue:
    assert isinstance(cell, list)
    status, value, evidence, page, box = cell
    if box is not None:
        assert isinstance(box, list)
        box = dict(zip(("x0", "y0", "x1", "y1"), box, strict=True))
    return {
        "status": status,
        "value": value,
        "evidence_text": evidence,
        "page": page,
        "bbox": box,
    }


def _fields(row: dict[str, JsonValue], names: tuple[str, ...]) -> dict[str, JsonValue]:
    return {key: _field(value) if key in names else value for key, value in row.items()}


def _extraction(text: str) -> ExtractionResult:
    data = json.loads(text)
    return ExtractionResult.model_validate(
        {
            "schema_version": "1",
            "doc_type": data["doc_type"],
            "header": _fields(data["header"], tuple(HEADER_FIELDS)),
            "lines": [_fields(line, tuple(LINE_FIELDS)) for line in data["lines"]],
        }
    )


MASTER: Final = MasterSnapshot(WorldFile.model_validate(json.loads(WORLD)))


def pinned(text: str, route: Route) -> ReconcileResult:
    """The document reconciled with an edit, choices, a confirmed quantity, a ledger with a
    sum that is not an integer, and earlier documents: every input has content to hash."""
    aliases = MASTER.unit_aliases()
    other = normalize(_extraction(text), [], aliases)
    return reconcile(
        DocContext(seq=7, sha256="1" * 64),
        normalize(_extraction(text), [FieldEdit("header.delivery_place", "2공장")], aliases),
        [Choice(ChoiceKind.UNIT, "p1-2", "EA"), Choice(ChoiceKind.ITEM, "p1-2", "EX-200")],
        [ConfirmedQty("p1-1", 55)],
        MASTER,
        RuleConfig(version="mdcontract 0.3.0"),
        LedgerView(po_numbers=frozenset({"PO-1"}), allocated={"PO-1#1": Fraction(5, 2)}),
        [PriorDoc(sha256="3" * 64), prior_doc("2" * 64, route, other)],
    )


def test_the_inbound_result_has_the_bytes_it_had() -> None:
    result = pinned(NOTE, Route.INBOUND)
    assert result.route is Route.INBOUND
    assert result.input_hashes.model_dump() == INBOUND_HASHES
    assert result.digest == INBOUND_DIGEST


def test_the_outbound_result_has_the_bytes_it_had() -> None:
    result = pinned(ORDER, Route.OUTBOUND)
    assert result.route is Route.OUTBOUND
    assert result.input_hashes.model_dump() == OUTBOUND_HASHES
    assert result.digest == OUTBOUND_DIGEST
