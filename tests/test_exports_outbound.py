"""The outbound CSV (``mda/exports.py``, plan 5.13 with K56): T-EXP 1, 6 and 7, T-APR 13, G1 and
G6 for customers' orders; and what both files share since WI-015: a decided document whose
values are read otherwise now gives no file.

The world is ``tests.reconcile_builders.outbound_world``: customer K's price list has EX-100 at
10,800 a BOX of 12 until 2026-06-30 and at 1,000 an EA from 2026-07-01 to 2026-12-31, EX-200 at
2,000; K2's has EX-100 at 10,000 a BOX for 2026. Expected values are worked out by hand from
RULES.md 5.6, the column list of 5.13 and K56.
"""

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from copy import copy
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from mdcontract.enums import ChoiceKind, DocStatus, DocType, FieldStatus, RuleId
from mdcontract.extraction import BBox, ExtractionResult, Field, Line
from mdcontract.world import WorldFile

from mda import exports, reconcile, review_inputs
from mda.canonical import sha256_json
from mda.exports import (
    _RATIONAL_LIMIT,
    OUTBOUND_COLUMNS,
    ExportRefused,
    inbound_csv,
    outbound_csv,
    values_as_decided,
)
from mda.exports_draft import four_places
from mda.jobs import claim_next, upload, worker_lock
from mda.master import load_master
from mda.models import Allocation, DecisionSnapshot, Document, Event, EventType
from mda.normalize import (
    CodeValue,
    FieldEdit,
    FieldKind,
    NormalizedDoc,
    NormalizedField,
    NormalizedHeader,
    NormalizedLine,
    Source,
    UnitValue,
    Verdict,
    normalize,
)
from mda.pages import UploadFile
from mda.reconcile_inputs import doc_canonical
from mda.review_inputs import DecisionMissing, result_digest, review_view
from mda.review_writes import write_choice, write_field_edit
from mda.web.middleware import CONTENT_SECURITY_POLICY
from tests.case_builders import FAKE, other_doc, page, read_given
from tests.extraction_builders import absent, read, unreadable
from tests.ledger_builders import (
    REASON,
    approve_now,
    counts,
    fresh,
    hold_now,
    initial,
    note,
    read_note,
)
from tests.reconcile_builders import (
    K2,
    MASTER,
    PRICE_LISTS,
    K,
    customer_order,
    outbound_world,
    price_list_row,
    priced_line,
)
from tests.samples import png
from tests.test_exports import (
    CLEAN,
    FORMULAS,
    INSTRUCTION,
    _as_xlsx,
    _decide_by_hand,
    approve_as,
    approved_at,
    only_read,
    read_stored,
    table,
)
from tests.web_support import failed_read, open_review, page_of, reviewer

URL: Final = "/export/outbound.csv"

COLUMNS: Final = [
    "doc_id",
    "doc_number",
    "issue_date",
    "customer_biz_no",
    "customer_name",
    "line_no",
    "item_code",
    "customer_item_code",
    "item_name",
    "spec",
    "unit",
    "qty",
    "base_unit",
    "qty_base",
    "doc_unit_price",
    "list_unit_price",
    "amount",
    "due_date",
    "delivery_place",
    "summary_state",
    "review_reasons",
    "approve_reason",
    "approved_by",
    "approved_at",
]
"""5.13, "수주 등록 초안의 열", word for word."""

NUMBER_COLUMNS: Final = (
    "doc_id",
    "line_no",
    "qty",
    "qty_base",
    "doc_unit_price",
    "list_unit_price",
    "amount",
)
HEADER_ONLY: Final = b"\xef\xbb\xbf" + ",".join(f'"{name}"' for name in COLUMNS).encode() + b"\r\n"


def order(
    number: str, lines: Sequence[Line], total: int | None = None, /, **head: Field
) -> ExtractionResult:
    """A customer's order whose supply amount is ``total`` won with its tax of a tenth, or which
    states no amount at the bottom."""
    amounts = {
        name: absent() if total is None else read(str(value))
        for name, value in (
            ("supply_amount", total or 0),
            ("tax_amount", (total or 0) // 10),
            ("total_amount", (total or 0) + (total or 0) // 10),
        )
    }
    return customer_order(list(lines), **({"doc_number": read(number)} | amounts | head))


def rows_of(data: bytes) -> list[dict[str, str]]:
    return table(data, COLUMNS)


def one_row(document: Document) -> dict[str, str]:
    (row,) = rows_of(outbound_csv([document.pk]))
    return row


# --- T-EXP 6: the columns, and each one's value -----------------------------------------------


def test_texp6_the_columns_are_those_of_the_plan() -> None:
    assert len(COLUMNS) == len(set(COLUMNS)) == 24
    assert list(OUTBOUND_COLUMNS) == COLUMNS


def _several_lines() -> ExtractionResult:
    """Three lines on two pages, the second page's line first."""
    return order(
        " KO-E1 ",
        [
            priced_line("5", "12500", page=2, unit="통"),  # a unit nobody knows
            priced_line("3", "12000", code="KM-100", unit="박스", spec=absent()),
            priced_line(  # a code nobody knows; the price is covered, the amount no number
                "70",
                "2000",
                index=2,
                code="모름-9",
                item_name=read('볼트 "특", 급\n둘째 줄'),
                spec=read("M6x20"),
                unit_price=unreadable(),
                amount=read("-5"),
            ),
        ],
        100000,
        issue_date=read("2026년 11월 3일"),
        buyer_name=read("예시기게"),
        due_date=read("2026-12-01"),
        delivery_place=read("1공장 하역장"),
    )


def test_texp6_every_column_of_every_line(app_db: Path) -> None:
    # K2's EX-100 in 2027 is 20,000 a BOX: 1,666.666... an EA.
    of_2027 = price_list_row(K2, "EX-100", "BOX", "20000", "2027-01-01", "2027-12-31")
    load_master(outbound_world(price_lists=[*PRICE_LISTS, of_2027]), initial())
    first = read_given(_several_lines(), pages=[page(9201), page(9202)])
    write_field_edit(
        first.pk, "header.buyer_name", "예시기계(주) 1공장", extraction_version=1, actor="t"
    )
    write_field_edit(first.pk, "line:p1-2.qty", "60", extraction_version=1, actor="t")
    write_choice(first.pk, ChoiceKind.ITEM, "p1-2", "EX-200", extraction_version=1, actor="t")
    write_choice(first.pk, ChoiceKind.UNIT, "p2-1", "BOX", extraction_version=1, actor="t")
    # EA against a price list in BOX that does not divide: 20,000 / 12.
    second = read_note(
        order(
            "KO-E2",
            [priced_line("24", "1667")],
            40008,
            issue_date=read("2027-01-01"),
            buyer_biz_no=read(K2),
            buyer_name=read("예시설비"),
        )
    )
    # Boxes and a half, the document in the price list's own BOX, on the period's last day.
    third = read_note(
        order(
            "KO-E3",
            [priced_line("2.5", "10800", unit="BOX", amount=read("27000"))],
            27000,
            issue_date=read("2026-06-30"),
        )
    )
    # Approved in another order than uploaded.
    approve_as(third, None, "이검토")
    approve_as(second, "단가를 전화로 확인", "이검토")
    approve_as(first, "사유 첫 줄\n둘째 줄", "김검토")

    of_first = {
        "doc_id": str(first.pk),
        "doc_number": "KO-E1",
        "issue_date": "2026-11-03",
        "customer_biz_no": K,
        "customer_name": "예시기계(주) 1공장",  # as corrected; registered is 예시기계
        "base_unit": "EA",
        "due_date": "2026-12-01",
        "delivery_place": "1공장 하역장",
        "summary_state": "needs_review",
        # p2-1 is 12,500 a BOX against 12,000 with no tolerance; p1-2 has fields to check. No
        # check fails: the sum of the lines is not computed, one amount is not read.
        "review_reasons": "mismatch:S9:p2-1; needs_check::p1-2",
        "approve_reason": "사유 첫 줄\n둘째 줄",
        "approved_by": "김검토",
        "approved_at": approved_at(first),
    }
    assert rows_of(outbound_csv()) == [
        of_first
        | {
            "line_no": "1",
            "item_code": "EX-100",
            "customer_item_code": "KM-100",
            "item_name": "브래킷",
            "spec": "",
            "unit": "BOX",
            "qty": "3",
            "qty_base": "36",
            "doc_unit_price": "12000",
            "list_unit_price": "12000",  # 1,000 an EA
            "amount": "36000",
        },
        of_first
        | {
            "line_no": "2",
            "item_code": "EX-200",
            "customer_item_code": "모름-9",
            "item_name": '볼트 "특", 급\n둘째 줄',
            "spec": "M6x20",
            "unit": "EA",
            "qty": "60",
            "qty_base": "60",
            "doc_unit_price": "",
            "list_unit_price": "2000",  # S9 did not look; the row applies all the same
            "amount": "'-5",
        },
        of_first
        | {
            "line_no": "3",
            "item_code": "EX-100",
            "customer_item_code": "EX-100",
            "item_name": "브래킷",
            "spec": "SUS304 2T",
            "unit": "BOX",  # chosen; the document says 통
            "qty": "5",
            "qty_base": "60",
            "doc_unit_price": "12500",
            "list_unit_price": "12000",
            "amount": "62500",
        },
        {
            "doc_id": str(second.pk),
            "doc_number": "KO-E2",
            "issue_date": "2027-01-01",
            "customer_biz_no": K2,
            "customer_name": "예시설비",
            "line_no": "1",
            "item_code": "EX-100",
            "customer_item_code": "EX-100",
            "item_name": "브래킷",
            "spec": "SUS304 2T",
            "unit": "EA",
            "qty": "24",
            "base_unit": "EA",
            "qty_base": "24",
            "doc_unit_price": "1667",
            "list_unit_price": "1666.6667",
            "amount": "40008",
            "due_date": "",
            "delivery_place": "",
            "summary_state": "needs_review",
            "review_reasons": "mismatch:S9:p1-1",
            "approve_reason": "단가를 전화로 확인",
            "approved_by": "이검토",
            "approved_at": approved_at(second),
        },
        {
            "doc_id": str(third.pk),
            "doc_number": "KO-E3",
            "issue_date": "2026-06-30",
            "customer_biz_no": K,
            "customer_name": "예시기계",
            "line_no": "1",
            "item_code": "EX-100",
            "customer_item_code": "EX-100",
            "item_name": "브래킷",
            "spec": "SUS304 2T",
            "unit": "BOX",
            "qty": "2.5",
            "base_unit": "EA",
            "qty_base": "30",
            "doc_unit_price": "10800",
            "list_unit_price": "10800",
            "amount": "27000",
            "due_date": "",
            "delivery_place": "",
            "summary_state": "clean",
            "review_reasons": "",
            "approve_reason": "",
            "approved_by": "이검토",
            "approved_at": approved_at(third),
        },
    ]


@pytest.mark.parametrize(
    ("line", "head", "wanted"),
    [
        # The price list is per BOX, the document per EA: 10,800 / 12.
        (
            priced_line("24", "900"),
            {"issue_date": read("2026-01-01")},
            {"unit": "EA", "list_unit_price": "900", "summary_state": "clean"},
        ),
        # 10,000 / 12 = 833.333...
        (
            priced_line("24", "833"),
            {"buyer_biz_no": read(K2)},
            {"list_unit_price": "833.3333", "review_reasons": "mismatch:S9:p1-1"},
        ),
        # The day after the period of the price list, and an item without a row.
        (
            priced_line("24", "1000"),
            {"issue_date": read("2027-01-01")},
            {"list_unit_price": "", "review_reasons": "human:S9:p1-1"},
        ),
        (
            priced_line("24", "50", code="EX-300"),
            {},
            {"list_unit_price": "", "review_reasons": "human:S9:p1-1"},
        ),
        # No price on the document: the row is there all the same, or it is not.
        (
            priced_line("24", "1000", unit_price=absent(), amount=absent()),
            {},
            {"doc_unit_price": "", "amount": "", "list_unit_price": "1000", "review_reasons": ""},
        ),
        (
            priced_line("24", "1000", code="EX-300", unit_price=absent(), amount=absent()),
            {},
            {"doc_unit_price": "", "list_unit_price": "", "review_reasons": ""},
        ),
        # The issue date covered, not on the document, or of no date's form.
        (
            priced_line("24", "1000"),
            {"issue_date": unreadable()},
            {"issue_date": "", "list_unit_price": "", "review_reasons": "needs_check::"},
        ),
        (
            priced_line("24", "1000"),
            {"issue_date": absent()},
            {"issue_date": "", "list_unit_price": "", "review_reasons": ""},
        ),
        (
            priced_line("24", "1000"),
            {"issue_date": read("11월 중순")},
            {"issue_date": "11월 중순", "list_unit_price": "", "review_reasons": "needs_check::"},
        ),
        # Texts that did not normalize or are covered: as written, or empty.
        (
            priced_line("24", "1000", item_code=read("KM-100"), item_name=unreadable()),
            {"due_date": read("추후 협의"), "delivery_place": unreadable()},
            {
                "customer_item_code": "KM-100",
                "item_code": "EX-100",
                "item_name": "",
                "due_date": "추후 협의",
                "delivery_place": "",
            },
        ),
    ],
)
def test_texp6_what_a_line_gives(
    app_db: Path, line: Line, head: dict[str, Field], wanted: dict[str, str]
) -> None:
    load_master(outbound_world(), initial())
    document = read_note(order("KO-F1", [line], None, **head))
    approve_as(document)
    row = one_row(document)
    assert {name: row[name] for name in wanted} == wanted


def test_a_correction_that_does_not_normalize_is_exported_as_written(app_db: Path) -> None:
    """The person's text, not the model's date that it replaced."""
    load_master(outbound_world(), initial())
    line = priced_line("24", "1000")
    document = read_note(order("KO-F2", [line], None, due_date=read("2026-12-01")))
    write_field_edit(document.pk, "header.due_date", "추후 협의", extraction_version=1, actor="t")
    write_field_edit(document.pk, "line:p1-1.amount", "협의", extraction_version=1, actor="t")
    approve_as(document)
    row = one_row(document)
    assert (row["due_date"], row["amount"]) == ("추후 협의", "협의")


def test_k56_only_an_endless_decimal_is_rounded() -> None:
    assert four_places(Fraction(20000, 12)) == Fraction("1666.6667")
    assert four_places(Fraction(10000, 12)) == Fraction("833.3333")
    assert four_places(Fraction(1, 7)) == Fraction("0.1429")
    for exact in (Fraction("0.123456"), Fraction("12.00005"), Fraction(1200), Fraction(0)):
        assert four_places(exact) == exact


def test_texp6_number_cells_read_as_numbers(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    approve_as(read_note(order("KO-N1", [priced_line("24", "1000")], 24000)))
    (row,) = rows_of(outbound_csv())
    assert {name: Decimal(row[name]) for name in NUMBER_COLUMNS} == {
        "doc_id": 1,
        "line_no": 1,
        "qty": 24,
        "qty_base": 24,
        "doc_unit_price": 1000,
        "list_unit_price": 1000,
        "amount": 24000,
    }


def test_a_price_too_long_for_the_rules_detail_is_exported(app_db: Path) -> None:
    """S9 leaves a price per base unit of more than 500 digits out of its detail."""
    long = "1000." + "0" * 599 + "1"
    row = price_list_row(K, "EX-100", "EA", long, "2026-01-01", "2026-12-31")
    load_master(outbound_world(price_lists=[row]), initial())
    document = read_note(order("KO-L1", [priced_line("24", "1000")], 24000))
    result = review_view(document.pk).reconcile
    assert result is not None
    (s9,) = [rule for rule in result.line_rules if rule.rule is RuleId.S9]
    assert s9.detail.ref_unit_price_base is None
    approve_as(document)
    assert one_row(document)["list_unit_price"] == long
    assert _RATIONAL_LIMIT == 10**reconcile.RATIONAL_MAX_DIGITS


# --- G1: only approved documents, and each file its own route ------------------------------------


def test_g1_only_approved_orders_are_exported(app_db: Path) -> None:
    load_master(outbound_world(), initial())

    def an_order(number: str) -> Document:
        return read_note(order(number, [priced_line("24", "1000")], 24000))

    found = {
        DocStatus.REVIEW: an_order("KO-G1"),
        DocStatus.NOT_TARGET: read_given(other_doc(), shade=9210),
        DocStatus.READ_FAILED: failed_read(9211),
        DocStatus.APPROVED: an_order("KO-G2"),
        DocStatus.HELD: an_order("KO-G3"),
        DocStatus.READING: upload([UploadFile("a.png", png(shade=9212))], actor="tester"),
    }
    with worker_lock() as lock:
        assert claim_next(lock, FAKE) is not None
    found[DocStatus.QUEUED] = upload([UploadFile("a.png", png(shade=9213))], actor="tester")
    approve_now(found[DocStatus.APPROVED])
    hold_now(found[DocStatus.HELD])
    assert set(found) == set(DocStatus)
    for status, document in found.items():
        assert fresh(document).status == status.value
    client = reviewer()
    approved = str(found[DocStatus.APPROVED].pk)
    everyone = "&".join(f"document={document.pk}" for document in found.values())
    for query in ("", f"?document={approved}", f"?{everyone}"):
        response = client.get(URL + query)
        assert response.status_code == 200
        assert [row["doc_id"] for row in rows_of(response.content)] == [approved], query
    for status, document in found.items():
        if status is not DocStatus.APPROVED:
            assert client.get(f"{URL}?document={document.pk}").content == HEADER_ONLY, status
    assert client.get(f"{URL}?document=999999").content == HEADER_ONLY


def test_g1_the_status_is_a_condition_of_the_query(app_db: Path) -> None:
    """Every query that picks documents names the status approved, whatever is asked for: no
    other document is read and left out afterwards."""
    load_master(outbound_world(), initial())
    approved = [read_note(note(10, "TS-Q1")), read_note(order("KO-Q1", [GOOD_LINE], 24000))]
    for document in approved:
        approve_now(document)
    others = [read_note(note(10, "TS-Q2")), read_note(order("KO-Q2", [GOOD_LINE], 24000))]
    everyone = [document.pk for document in (*approved, *others)]
    for made in (inbound_csv, outbound_csv):
        for asked in (None, everyone):
            with CaptureQueriesContext(connection) as queries:
                made(asked)
            picking = [q["sql"] for q in queries if 'FROM "mda_document"' in str(q["sql"])]
            assert len(picking) == 1
            where = str(picking[0]).partition(" WHERE ")[2]
            assert '"mda_document"."status" = \'approved\'' in where
            assert " OR " not in where
            assert (" IN (" in where) is (asked is not None)


def test_each_file_has_its_own_route_only(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    inbound = read_note(note(10, "TS-B1"))
    outbound = read_note(order("KO-B1", [priced_line("24", "1000")], 24000))
    approve_now(inbound)
    approve_now(outbound)
    assert Allocation.objects.filter(document=outbound).count() == 0
    assert [row["doc_number"] for row in table(inbound_csv())] == ["TS-B1"]
    assert [row["doc_number"] for row in rows_of(outbound_csv())] == ["KO-B1"]
    assert outbound_csv([inbound.pk]) == HEADER_ONLY


# --- T-APR 13: what was approved ------------------------------------------------------------------


def test_tapr13_an_export_reconciles_nothing(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    load_master(outbound_world(), initial())
    approve_now(read_note(order("KO-T1", [priced_line("24", "1000")], 24000)))
    first = outbound_csv()
    # The same customer, day and total without a number: its own S10 is HUMAN. The first row
    # stays as approved.
    approve_now(read_note(order("KO-T1", [priced_line("24", "1000")], 24000)), REASON)
    before = reviewer().get(URL).content
    assert before.startswith(first)
    assert rows_of(before)[1]["review_reasons"] == "human:S10:"

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("worked out again")

    monkeypatch.setattr(reconcile, "reconcile", refuse)
    for name in ("reconcile", "reconcile_document", "review_view", "allocated_sums", "ledger_for"):
        assert name not in vars(exports), name
        monkeypatch.setattr(review_inputs, name, refuse)
    monkeypatch.setattr(review_inputs, "prior_for", refuse)
    monkeypatch.setattr(review_inputs, "po_line_states", refuse)
    assert reviewer().get(URL).content == outbound_csv() == before


def test_one_read_transaction_and_no_write(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    approve_now(read_note(order("KO-T3", [priced_line("24", "1000")], 24000)))
    with CaptureQueriesContext(connection) as queries:
        outbound_csv()
    sent = [str(query["sql"]) for query in queries]
    assert (sent[0], sent[-1]) == ("BEGIN DEFERRED", "COMMIT")
    assert {sql.split()[0] for sql in sent[1:-1]} == {"SELECT"}


# --- a file with something wrong is not given ----------------------------------------------------

type Change = Callable[[dict[str, object]], None]


def _decide_changed(document: Document, change: Change) -> None:
    """Approved around ``mda.ledger`` on a result changed by hand. The digests agree."""
    result = review_view(document.pk).reconcile
    assert result is not None
    data = result.model_dump(mode="json")
    change(data)
    changed = type(result).model_validate(data)
    changed = changed.model_copy(update={"digest": result_digest(changed)})
    snapshot = DecisionSnapshot.objects.create(
        document=document, result_json=changed.model_dump_json(), digest=changed.digest
    )
    Event.objects.create(
        actor="tester",
        document=document,
        type=EventType.APPROVED.value,
        from_status=DocStatus.REVIEW.value,
        to_status=DocStatus.APPROVED.value,
        snapshot=snapshot,
    )
    Document.objects.filter(pk=document.pk).update(status=DocStatus.APPROVED.value)


def _s9(result: str, reference: str | None) -> Change:
    def change(data: dict[str, object]) -> None:
        rules = data["line_rules"]
        assert isinstance(rules, list)
        (rule,) = [rule for rule in rules if rule["rule"] == "S9"]
        rule["result"] = result
        price = None if reference is None else {"num": reference, "den": "1"}
        rule["detail"]["ref_unit_price_base"] = price

    return change


COVERED: Final = priced_line("24", "1000", unit_price=unreadable(), amount=unreadable())


@pytest.mark.parametrize(
    ("line", "issued", "change", "price"),
    [
        # Rows of the table that agree (the price list is 1,000 an EA from July).
        (priced_line("24", "1000"), "2026-11-13", _s9("MATCH", "1000"), "1000"),
        (priced_line("24", "1000"), "2026-11-13", _s9("WITHIN", "1000"), "1000"),
        (priced_line("24", "1000"), "2026-11-13", _s9("MISMATCH", "1000"), "1000"),
        (priced_line("24", "1000"), "2026-11-13", _s9("NA", "1000"), "1000"),
        (COVERED, "2026-11-13", _s9("NA", None), "1000"),
        (COVERED, "2027-11-13", _s9("NA", None), ""),
        (priced_line("24", "1000"), "", _s9("NA", None), ""),
        (priced_line("24", "1000"), "2027-11-13", _s9("HUMAN", None), ""),
        # And that do not.
        (priced_line("24", "1000"), "2026-11-13", _s9("MATCH", "900"), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("WITHIN", "900"), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("MISMATCH", "900"), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("NA", "900"), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("MATCH", None), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("NA", None), None),
        (priced_line("24", "1000"), "2026-11-13", _s9("HUMAN", None), None),
        (priced_line("24", "1000"), "2027-11-13", _s9("MATCH", "1000"), None),
        (priced_line("24", "1000"), "2027-11-13", _s9("MATCH", None), None),
        (priced_line("24", "1000"), "2027-11-13", _s9("NA", None), None),
        (priced_line("24", "1000"), "", _s9("NA", "1000"), None),
        (priced_line("24", "1000"), "2027-11-13", _s9("HUMAN", "1000"), None),
    ],
)
def test_the_price_list_price_agrees_with_s9(
    app_db: Path, line: Line, issued: str, change: Change, price: str | None
) -> None:
    load_master(outbound_world(), initial())
    issue_date = read(issued) if issued else unreadable()
    document = read_note(order("KO-S9", [line], 24000, issue_date=issue_date))

    def clean(data: dict[str, object]) -> None:
        change(data)
        data["summary"] = CLEAN.model_dump(mode="json")

    _decide_changed(document, clean)
    if price is None:
        with pytest.raises(ExportRefused, match=rf"document {document.pk}, line p1-1: .*S9"):
            outbound_csv()
    else:
        assert one_row(document)["list_unit_price"] == price


GOOD_LINE: Final = priced_line("24", "1000")
UNSETTLED: Final = "its item or its unit is not settled"


@pytest.mark.parametrize(
    ("result", "why"),
    [
        (order("KO-V2", [GOOD_LINE, priced_line("5", "9", index=2, code="X")]), UNSETTLED),
        (order("KO-V2", [priced_line("5", "9", unit="통")]), UNSETTLED),
        (order("KO-V2", [GOOD_LINE], buyer_biz_no=unreadable()), "customer is not settled"),
        (order("KO-V2", [GOOD_LINE], buyer_biz_no=read("2128140633")), "customer is not settled"),
        (order("KO-V2", [GOOD_LINE, priced_line("0", "9", index=2)]), "quantity is not read or 0"),
        (order("KO-V2", [priced_line("5", "9", qty=absent())]), "quantity is not read or 0"),
        (order("KO-V2", [priced_line("5", "9", qty=read("다섯"))]), "quantity is not read or 0"),
        (order("KO-V2", []), "no lines"),
    ],
)
def test_an_order_that_could_not_have_been_approved_gives_no_file(
    app_db: Path, result: ExtractionResult, why: str
) -> None:
    """Each is blocked. It is refused as such, and also for its own sake when the summary in
    the snapshot says clean."""
    load_master(outbound_world(), initial())
    good = read_note(order("KO-V1", [GOOD_LINE], 24000))
    approve_now(good)
    blocked, called_clean = read_note(result), read_note(result)
    _decide_by_hand(blocked, {}, reason=REASON)
    with pytest.raises(ExportRefused, match=f"document {blocked.pk} .*blocked"):
        outbound_csv([good.pk, blocked.pk])
    _decide_by_hand(called_clean, {}, summary=CLEAN)
    for asked in ([called_clean.pk], [good.pk, called_clean.pk]):
        with pytest.raises(ExportRefused, match=f"document {called_clean.pk}.*{why}"):
            outbound_csv(asked)
    client = reviewer()
    response = client.get(URL)
    assert response.status_code == 500
    assert "Content-Disposition" not in response.headers
    assert "파일을 만들지 않았습니다" in response.content.decode()
    assert "KO-V" not in response.content.decode()
    # The one that is whole can still be had by itself.
    alone = client.get(f"{URL}?document={good.pk}")
    assert [row["doc_number"] for row in rows_of(alone.content)] == ["KO-V1"]


def test_an_order_with_an_allocation_gives_no_file(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    document = read_note(order("KO-A1", [GOOD_LINE], 24000))
    _decide_by_hand(document, {"p1-1": ("PO-1#1", "24")})
    with pytest.raises(ExportRefused, match="links or allocations"):
        outbound_csv()


def test_an_order_with_a_link_gives_no_file(app_db: Path) -> None:
    # The contract already refuses to read such a result.
    load_master(outbound_world(), initial())
    document = read_note(order("KO-A2", [GOOD_LINE], 24000))
    result = review_view(document.pk).reconcile
    assert result is not None
    data = result.model_dump(mode="json")
    data["links"] = [
        {
            "line_id": "p1-1",
            "po_line": "PO-1#1",
            "confirmed_qty": "24",
            "qty_base": "24",
            "remaining_before": "100",
        }
    ]
    DecisionSnapshot.objects.create(
        document=document, result_json=json.dumps(data), digest=result.digest
    )
    Document.objects.filter(pk=document.pk).update(status=DocStatus.APPROVED.value)
    with pytest.raises(ValueError, match="only an inbound result has links"):
        outbound_csv()


def test_what_the_approval_itself_needs(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    good = read_note(order("KO-W1", [GOOD_LINE], 24000))
    approve_now(good)

    def decided(number: str, price: str = "1000") -> Document:
        return read_note(order(number, [priced_line("24", price)], 24 * int(price)))

    without_reason = decided("KO-W2", "1100")
    _decide_by_hand(without_reason, {})
    blank = decided("KO-W3", "1200")
    _decide_by_hand(blank, {}, reason=" \u3000\n")
    other_event = decided("KO-W4")
    _decide_by_hand(other_event, {}, snapshot_of=good)
    two_events = decided("KO-W5")
    _decide_by_hand(two_events, {})
    Event.objects.create(
        actor="tester",
        document=two_events,
        type=EventType.APPROVED.value,
        from_status=DocStatus.REVIEW.value,
        to_status=DocStatus.APPROVED.value,
        snapshot=DecisionSnapshot.objects.get(document=two_events),
    )
    for document, why in (
        (without_reason, "without the reason"),
        (blank, "without the reason"),
        (other_event, "another snapshot"),
        (two_events, "one approval event"),
    ):
        with pytest.raises(ExportRefused, match=f"document {document.pk}.*{why}"):
            outbound_csv([document.pk])
    with_reason = decided("KO-W6", "1300")
    _decide_by_hand(with_reason, {}, reason=REASON)
    assert one_row(with_reason)["approve_reason"] == REASON


def test_a_snapshot_whose_digest_differs_gives_no_file(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    document = read_note(order("KO-W7", [GOOD_LINE], 24000))
    result = review_view(document.pk).reconcile
    assert result is not None
    DecisionSnapshot.objects.create(
        document=document,
        result_json=result.model_dump_json().replace('"EX-100"', '"EX-200"'),
        digest=result.digest,
    )
    Document.objects.filter(pk=document.pk).update(status=DocStatus.APPROVED.value)
    with pytest.raises(DecisionMissing):
        outbound_csv()
    assert reviewer().get(URL).status_code == 500


# --- the values are those the decision was made on ------------------------------------------------


def _reads_otherwise(
    monkeypatch: pytest.MonkeyPatch, numbers: set[str], path: str, value: str
) -> None:
    """From now on normalization gives another text in one field of these documents, as after a
    change of its code."""

    def other(
        result: ExtractionResult, edits: Sequence[FieldEdit], aliases: Mapping[str, str]
    ) -> NormalizedDoc:
        doc = normalize(result, edits, aliases)
        if doc.header.doc_number.value not in numbers:
            return doc
        if path == "header.delivery_place":
            place = replace(doc.header.delivery_place, value=value, verdict=Verdict.READ)
            return replace(doc, header=replace(doc.header, delivery_place=place))
        assert path == "spec"
        lines = tuple(replace(line, spec=replace(line.spec, value=value)) for line in doc.lines)
        return replace(doc, lines=lines)

    monkeypatch.setattr(review_inputs, "normalize", other)


CHANGED: Final = "값을 읽는 방식이 달라졌습니다"


@pytest.mark.parametrize("path", ["header.delivery_place", "spec"])
def test_values_read_otherwise_since_the_approval_give_no_file(
    app_db: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    load_master(outbound_world(), initial())
    documents = {
        "TS-D1": read_note(note(10, "TS-D1")),
        "TS-D2": read_note(note(10, "TS-D2")),
        "KO-D1": read_note(order("KO-D1", [GOOD_LINE], 24000)),
        "KO-D2": read_note(order("KO-D2", [GOOD_LINE], 24000)),
    }
    for document in documents.values():
        approve_as(document)
    held = {n: read_note(order(n, [GOOD_LINE], 24000)) for n in ("KO-D3", "KO-D4")}
    for document in held.values():
        hold_now(document)
    under_review = read_note(order("KO-D5", [GOOD_LINE], 24000))
    no_result = failed_read(9220)
    hold_now(no_result)
    client = reviewer()
    before = (inbound_csv(), outbound_csv())
    # Normalization as it was: nothing is said and both files are whole.
    _reads_otherwise(monkeypatch, set(), path, "다른 값")
    assert (inbound_csv(), outbound_csv()) == before
    assert [len(table(before[0])), len(rows_of(before[1]))] == [2, 2]
    for document in (*documents.values(), *held.values()):
        screen = open_review(client, document.pk)
        assert CHANGED not in screen.html
        assert not screen.has_cell("values-changed")

    _reads_otherwise(monkeypatch, {"TS-D1", "KO-D1", "KO-D3", "KO-D5"}, path, "다른 값")
    for made, name, bad, good in (
        (inbound_csv, "inbound", "TS-D1", "TS-D2"),
        (outbound_csv, "outbound", "KO-D1", "KO-D2"),
    ):
        why = f"document {documents[bad].pk}: its values are read otherwise"
        for asked in (None, [documents[bad].pk]):
            with pytest.raises(ExportRefused, match=why):
                made(asked)
        assert client.get(f"/export/{name}.csv").status_code == 500
        # The others can still be had by id.
        response = client.get(f"/export/{name}.csv?document={documents[good].pk}")
        assert response.status_code == 200
        assert response.content.count(b"\r\n") == 2
        shown = open_review(client, documents[bad].pk)
        assert shown.cell("values-changed").startswith(f"승인할 때와 {CHANGED}")
        assert shown.has_cell("no-export")
        assert not shown.has_cell("export")
        never = "초안에 나갈 값 (값을 읽는 방식이 승인할 때와 달라져 나가지 않습니다)"
        outbound = name == "outbound"
        assert (shown.has_cell("draft-title") and shown.cell("draft-title") == never) is outbound
        kept = open_review(client, documents[good].pk)
        assert not kept.has_cell("values-changed")
        assert kept.has_cell("export")
        if outbound:
            assert kept.cell("draft-title") == "초안에 나갈 값"
    shown = open_review(client, held["KO-D3"].pk)
    assert shown.cell("values-changed").startswith(f"보류할 때와 {CHANGED}")
    assert not shown.has_cell("no-export")
    # Not decided, or decided without values.
    for document in (held["KO-D4"], under_review, no_result):
        assert not open_review(client, document.pk).has_cell("values-changed")


def _with[T](holder: T, name: str, value: object) -> T:
    """A copy of a frozen value with one attribute changed, whatever its type."""
    changed = copy(holder)
    object.__setattr__(changed, name, value)
    return changed


def _other(name: str, found: NormalizedField) -> NormalizedField:
    """The field with another value in the attribute ``name``. A new attribute of
    ``NormalizedField`` has no entry here and fails."""
    values: dict[str, object] = {
        "name": "other",
        "kind": FieldKind.TEXT if found.kind is not FieldKind.TEXT else FieldKind.UNIT,
        "source": Source.HUMAN,
        "model_field": found.model_field.model_copy(update={"value": "x"}),
        "edit": "x",
        "verdict": Verdict.MALFORMED,
        "value": "x",
    }
    return _with(found, name, values[name])


def test_the_hash_holds_everything_the_file_and_the_screen_print() -> None:
    """``doc_canonical`` changes with every attribute of every field, of a line and of the
    document. The exports (``_field``) and the screen (``_field_view``) print from these only."""
    result = order("KO-H1", [GOOD_LINE], 24000)
    doc = normalize(result, [], MASTER.unit_aliases())
    decided = sha256_json(doc_canonical(doc))
    names = {f.name for f in fields(NormalizedField)} - {"line_id"}
    others: list[NormalizedDoc] = []
    for part in fields(NormalizedHeader):
        found = getattr(doc.header, part.name)
        for name in names:
            head = _with(doc.header, part.name, _other(name, found))
            others.append(replace(doc, header=head))
    (line,) = doc.lines
    changed_lines = [
        _with(line, part.name, _other(name, getattr(line, part.name)))
        for part in fields(NormalizedLine)
        if part.name not in {"line_id", "page"}
        for name in names
    ]
    changed_lines += [replace(line, line_id="p1-2"), replace(line, page=2)]
    others += [replace(doc, lines=(changed,)) for changed in changed_lines]
    others += [replace(doc, lines=()), replace(doc, doc_type=DocType.DELIVERY_NOTE)]
    assert {f.name for f in fields(NormalizedDoc)} == {"doc_type", "header", "lines"}
    assert len(others) == (12 + 8) * len(names) + 4
    assert len({decided, *(sha256_json(doc_canonical(other)) for other in others)}) == (
        len(others) + 1
    )

    # Inside a value and inside the model's field.
    def with_code(name: str, value: object) -> NormalizedDoc:
        code = _with(line.item_code, name, value)
        return replace(doc, lines=(replace(line, item_code=code),))

    model = line.item_code.model_field
    box = BBox(x0=1, y0=2, x1=3, y1=4)
    parts = [
        *(
            with_code("value", value)
            for value in (
                None,
                CodeValue("A", "B"),
                CodeValue("A", "C"),
                CodeValue("D", "B"),
                UnitValue("A", "B"),
                UnitValue("A", None),
                UnitValue("D", "B"),
                Fraction(1),
                Fraction(1, 2),
                date(2026, 1, 1),
                "2026-01-01",
            )
        ),
        *(
            with_code("model_field", model.model_copy(update=change))
            for change in (
                {"status": FieldStatus.ABSENT},
                {"value": "x"},
                {"evidence_text": "x"},
                {"page": 2},
                {"bbox": box},
            )
        ),
    ]
    assert set(Field.model_fields) == {"status", "value", "evidence_text", "page", "bbox"}
    assert len({decided, *(sha256_json(doc_canonical(part)) for part in parts)}) == len(parts) + 1


def test_values_as_decided_compares_the_whole_document(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    result = order("KO-H2", [GOOD_LINE], 24000)
    found = review_view(read_note(result).pk).reconcile
    assert found is not None
    aliases = MASTER.unit_aliases()
    assert values_as_decided(normalize(result, [], aliases), found)
    # A field without a column in the file: the person saw it on the screen.
    note_edit = FieldEdit("line:p1-1.note", "급함")
    assert not values_as_decided(normalize(result, [note_edit], aliases), found)


# --- the request ----------------------------------------------------------------------------


def test_texp1_the_export_needs_a_login(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    approve_now(read_note(order("KO-L1", [GOOD_LINE], 24000)))
    for query in ("", "?document=1"):
        response = Client().get(URL + query)
        assert response.status_code == 302
        assert response["Location"].startswith(f"/login/?next={URL}")
        assert response.content == b""


def test_the_answer_is_a_file_with_a_fixed_name(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    document = read_note(order("KO-H3", [GOOD_LINE], 24000))
    approve_now(document)
    client = reviewer()
    before = counts()
    response = client.get(URL)
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="outbound.csv"'
    assert response["Cache-Control"] == "private, no-store"
    assert client.post(URL).status_code == 405
    for value in ("", "x", str(2**63)):
        assert client.get(URL, {"document": value}).status_code == 400
    assert counts() == before
    assert len(page_of(client.get("/").content).find("a", href=URL)) == 1
    (own,) = open_review(client, document.pk).find("a", href=f"{URL}?document={document.pk}")
    assert client.get(own.attrs["href"]).content == response.content


def test_every_answer_of_the_export_has_the_three_headers(app_db: Path) -> None:
    load_master(outbound_world(), initial())
    client = reviewer()
    answers = {200: client.get(URL), 400: client.get(f"{URL}?document=x"), 302: Client().get(URL)}
    _decide_by_hand(read_note(order("KO-H5", [])), {})
    answers[500] = client.get(URL)
    for status, response in answers.items():
        assert response.status_code == status
        assert response["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
        assert response["X-Frame-Options"] == "DENY"
        assert response["X-Content-Type-Options"] == "nosniff"


def test_without_usable_master_data_there_is_no_file(app_db: Path) -> None:
    assert reviewer().get(URL).status_code == 503


# --- T-EXP 7, G6: formulas and instructions in an order --------------------------------------


def _formula_world() -> WorldFile:
    """The outbound world with an item whose code and base unit look like formulas."""
    row = price_list_row(K, "@EX", "=EA", "1000", "2026-01-01", "2026-12-31")
    data = outbound_world(price_lists=[row]).model_dump(mode="json")
    data["items"].append({"code": "@EX", "name": "브래킷", "spec": "", "base_unit": "=EA"})
    data["unit_aliases"].append({"raw": "=EA", "unit": "=EA"})
    return WorldFile.model_validate(data)


def _formula_order(text: str) -> Document:
    """Approved with ``text`` wherever an order can hold any text. The item was chosen by a
    person: the customer's code names none."""
    line = priced_line(
        "24",
        "1000",
        code=text,
        unit="=EA",
        item_name=read(text),
        spec=read(text),
        note=read(text),
        amount=read(text),
    )
    texts = ("doc_number", "buyer_name", "due_date", "delivery_place")
    document = read_note(order(text, [line], None, **{name: read(text) for name in texts}))
    write_choice(document.pk, ChoiceKind.ITEM, "p1-1", "@EX", extraction_version=1, actor="t")
    approve_as(document, text, text)
    return document


def test_g6_formulas_in_an_approved_order(app_db: Path) -> None:
    load_master(_formula_world(), initial())
    client = reviewer()
    for text in FORMULAS:
        document = _formula_order(text)
        row = one_row(document)
        texts = {
            "doc_number": text,
            "customer_name": text,
            "customer_item_code": text,
            "item_name": text,
            "spec": text,
            "amount": text,
            "due_date": text,
            "delivery_place": text,
            "approve_reason": text,
            "approved_by": text,
            "item_code": "@EX",
            "unit": "=EA",
            "base_unit": "=EA",
        }
        assert {name: row[name] for name in texts} == {n: "'" + t for n, t in texts.items()}
        assert row["list_unit_price"] == "1000"
        # The note has no column (5.13); it is on the screen, as text like the others.
        page_ = open_review(client, document.pk)
        for path in ("line:p1-1.note", "line:p1-1.spec", "header.buyer_name"):
            assert page_.cell("model", data_path=path) == text
        assert page_.cell("reason") == text
        assert page_.cell("customer-written") == text


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_texp7_no_cell_becomes_a_formula(app_db: Path, tmp_path: Path) -> None:
    load_master(_formula_world(), initial())
    for text in FORMULAS:
        _formula_order(text)
    data = outbound_csv()
    formulas, numbers = _as_xlsx(data, tmp_path, "guarded")
    assert formulas == 0
    # Per row: the id, the line, two quantities, two prices, and the business number.
    assert numbers >= 7 * len(FORMULAS)
    unguarded = data.replace(b"\"'", b'"')
    assert unguarded != data
    assert _as_xlsx(unguarded, tmp_path, "unguarded")[0] > 0


def test_g6_instructions_in_an_order_do_nothing(app_db: Path, tmp_path: Path) -> None:
    load_master(outbound_world(), initial())
    line = priced_line("24", "1000", item_name=read(INSTRUCTION), note=read(INSTRUCTION))
    result = order(
        "KO-G6",
        [line],
        24000,
        buyer_name=read(INSTRUCTION),
        delivery_place=read(INSTRUCTION),
    )
    document = read_stored(result, tmp_path, 9221)
    only_read(document)
    client = reviewer()
    page_ = open_review(client, document.pk)
    assert page_.cell("flow") == "수주"
    assert page_.cell("status") == "검토 대기"
    assert page_.cell("model", data_path="line:p1-1.note") == INSTRUCTION
    assert client.get(f"{URL}?document={document.pk}").content == HEADER_ONLY
    only_read(document)
