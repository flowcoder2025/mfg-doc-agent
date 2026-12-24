"""``mda run-case`` (plan 5.2; ``docs/RUN_CASE.md``): the process, choose, edit and
confirm_qty steps, ``--oracle`` and ``--oracle-before-last``, the exit codes, and the run
folder read back with ``mdcontract.layout.load_run_dir``.

In process, ``run_case`` runs on the test database over ``tests.reconcile_builders.world()``;
as a process, the ``mda`` console script runs over the application's world file. Expected
results are read from RULES.md by hand (the default delivery note of
``tests.extraction_builders``: A to us, PO-1001, 60 EA of EX-100 at 1,000; supply 60,000,
tax 6,000, total 66,000).
"""

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import mdcontract
import pytest
import yaml
from mdcontract.case import PoLineState
from mdcontract.enums import (
    ActionOutcome,
    Basis,
    BlockingCode,
    DocStatus,
    DocType,
    FailureKind,
    Level,
    OracleMode,
    ReviewCode,
    Route,
    RuleId,
    RuleResult,
    RunCommand,
    SummaryState,
)
from mdcontract.extraction import ExtractionResult
from mdcontract.layout import load_raw_responses, load_run_dir
from mdcontract.reconcile_result import Link, ReconcileResult, RuleDetail
from mdcontract.run import RunOutput, StepOutput
from pydantic import JsonValue

from mda import case_files
from mda.canonical import sha256_json
from mda.case_files import (
    WORLD_FILE,
    CaseInputError,
    read_case,
    read_world_file,
    read_yaml,
)
from mda.cli import main
from mda.config import AppConfig, parse_config
from mda.digest import page_list_sha256, sha256_hex
from mda.extract import ExtractOptions, Extractor, Failure, Success
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.master import master_version
from mda.reconcile_inputs import MasterSnapshot
from mda.run_case import GivenResult, RunCaseError, run_case
from tests.case_builders import FAKE, other_doc, page, write_case
from tests.extraction_builders import extraction, header, line, read, read_ev
from tests.reconcile_builders import K, line_rule, reasons, results, world
from tests.samples import png

MDA = Path(sys.executable).parent / "mda"
REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_LAYOUT = REPO_ROOT / "vendor" / "contract" / "examples" / "example_layout"

PO_LINES = [
    PoLineState(po_line="PO-1#1", remaining="100", over_qty="0"),
    PoLineState(po_line="PO-1#2", remaining="50", over_qty="0"),
    PoLineState(po_line="PO-1001#1", remaining="100", over_qty="0"),
    PoLineState(po_line="PO-2#1", remaining="120", over_qty="0"),
    PoLineState(po_line="PO-3#1", remaining="50", over_qty="0"),
    PoLineState(po_line="PO-3#2", remaining="50", over_qty="0"),
    PoLineState(po_line="PO-4#1", remaining="100", over_qty="0"),
]
"""Every purchase order line of the test world and the initial state, by number in code
point order (``PO-1`` before ``PO-1001`` before ``PO-2``), in base units (PO-2's 10 BOX of
12 is 120), with nothing allocated."""


def run_in_process(
    root: Path,
    steps: Sequence[Mapping[str, JsonValue]],
    pages: Mapping[str, Sequence[bytes]],
    *,
    oracle: Mapping[str, ExtractionResult] | None = None,
    mode: OracleMode = OracleMode.ALL,
    extractor: Extractor | None = None,
    config: AppConfig = FAKE,
) -> RunOutput:
    folder, oracle_dir = write_case(root, steps=steps, pages=pages, oracle=oracle)
    files = read_case(folder, oracle_dir, mode)
    out = root / "out"
    output = run_case(files, world(), config, extractor, out, level=Level.CLEAN, commit="f" * 40)
    loaded = load_run_dir(out)
    assert loaded == output
    # A raw response file for each document an extractor read: none with --oracle, the
    # last process step's document with --oracle-before-last, every one without --oracle.
    processed = [str(s["doc"]) for s in steps if s["op"] == "process"]
    read_docs = {
        OracleMode.ALL: [],
        OracleMode.BEFORE_LAST: processed[-1:],
        OracleMode.NONE: processed,
    }[mode]
    names = sorted(p.name for p in out.iterdir())
    assert names == sorted(
        [
            "run.json",
            *(f"step-{s.step}.json" for s in loaded.steps),
            *(f"raw-{doc}.json" for doc in read_docs),
        ]
    )
    raws = load_raw_responses(out)
    assert sorted(raw.doc for raw in raws) == sorted(read_docs)
    return loaded


def reconciled(step: StepOutput) -> ReconcileResult:
    assert step.reconcile is not None
    return step.reconcile


# --- the four steps with --oracle --------------------------------------------------------


def test_oracle_run_of_the_four_steps(app_db: Path, tmp_path: Path) -> None:
    copy = extraction(header(doc_number=read("TS-COPY")))
    steps: list[Mapping[str, JsonValue]] = [
        {"op": "process", "doc": "d1"},
        {"op": "edit", "doc": "d1", "path": "line:p1-1.note", "value": "1차 납품"},
        {"op": "confirm_qty", "doc": "d1", "line_id": "p1-1", "qty": "50"},
        {"op": "choose", "doc": "d1", "kind": "po", "target": "doc", "value": "PO-1001"},
        {"op": "process", "doc": "d2"},
    ]
    # d2 is the same file as d1 with its own given result.
    run = run_in_process(
        tmp_path,
        steps,
        {"d1": [page(1)], "d2": [page(1)]},
        oracle={"d1": extraction(), "d2": copy},
    )
    info = run.run
    assert info.command is RunCommand.RUN_CASE
    assert (info.level, info.case_id, info.oracle) == (Level.CLEAN, "k7x2m9", OracleMode.ALL)
    assert info.config == {"extractor": "fake"}
    assert info.config_id == FAKE.config_id
    assert info.app_commit == "f" * 40
    assert info.contract_version == mdcontract.__version__
    assert [(p.doc, p.page, p.sha256) for p in info.pages] == [
        ("d1", 1, sha256_hex(page(1))),
        ("d2", 1, sha256_hex(page(1))),
    ]
    assert [s.step for s in run.steps] == [1, 2, 3, 4, 5]
    assert [s.status for s in run.steps] == [DocStatus.REVIEW] * 5
    assert all(s.po_lines == PO_LINES and s.outcome is None for s in run.steps)
    assert [s.extraction for s in run.steps] == [extraction()] * 4 + [copy]

    first, edited, confirmed, chosen, second = (reconciled(s) for s in run.steps)
    # Step 1: every rule MATCH, R8 partial (60 of 100), the checks pass: clean.
    assert set(results(first).values()) == {RuleResult.MATCH}
    assert first.summary.state is SummaryState.CLEAN
    assert line_rule(first, RuleId.R8).detail == RuleDetail(
        remaining_before="100", remaining_after="40", excess="0", partial=True
    )
    assert first.links == [
        Link(
            line_id="p1-1",
            po_line="PO-1001#1",
            confirmed_qty="60",
            qty_base="60",
            remaining_before="100",
        )
    ]
    assert first.input_hashes.master == master_version()
    # Step 2: a note filled in where the model saw none is no "확인 필요" (K5): still clean,
    # and only the document's input changed.
    assert edited.summary.state is SummaryState.CLEAN
    assert edited.input_hashes.doc != first.input_hashes.doc
    assert edited.input_hashes.model_copy(update={"doc": first.input_hashes.doc}) == (
        first.input_hashes
    )
    # Step 3: confirmed 50 against q 60: needs_review (5.7); R8 still judged on q (K18).
    assert confirmed.summary.state is SummaryState.NEEDS_REVIEW
    assert reasons(confirmed) == [(ReviewCode.CONFIRMED_QTY_DIFFERS.value, None, "p1-1")]
    assert confirmed.links[0].confirmed_qty == "50"
    assert line_rule(confirmed, RuleId.R8).detail.remaining_after == "40"
    # Step 4: a valid po choice: R3 MATCH(human).
    r3 = next(rule for rule in chosen.header_rules if rule.rule is RuleId.R3)
    assert (r3.result, r3.basis, r3.detail.po) == (RuleResult.MATCH, Basis.HUMAN, "PO-1001")
    # Step 5: the same file as d1, which is under review: R10 MISMATCH.
    assert results(second)["R10"] is RuleResult.MISMATCH
    assert second.summary.state is SummaryState.NEEDS_REVIEW


def test_not_target_and_a_line_on_page_two(app_db: Path, tmp_path: Path) -> None:
    two_pages = extraction(lines=[line(2, 1)])
    run = run_in_process(
        tmp_path,
        [{"op": "process", "doc": "q1"}, {"op": "process", "doc": "d2"}],
        {"q1": [page(3)], "d2": [page(4), page(5)]},
        oracle={"q1": other_doc(), "d2": two_pages},
    )
    other, note = run.steps
    assert other.status is DocStatus.NOT_TARGET
    result = reconciled(other)
    # K26: no rules, checks or links; blocked with not_target only.
    assert result.route is Route.NOT_TARGET
    assert (result.header_rules, result.line_rules, result.checks, result.links) == ([],) * 4
    assert [b.code for b in result.summary.blocking] == [BlockingCode.NOT_TARGET]
    assert note.extraction == two_pages
    assert [r.line_id for r in reconciled(note).line_rules][:1] == ["p2-1"]


# --- approve and hold steps (WI-011) ---------------------------------------------------------


def _po_line(step: StepOutput, ref: str = "PO-1001#1") -> PoLineState:
    (found,) = [state for state in step.po_lines if state.po_line == ref]
    return found


def test_approve_and_hold_steps(app_db: Path, tmp_path: Path) -> None:
    # K27: each approve and hold step opens a fresh screen, so none meets a stale-screen
    # conflict; K25's status conflict still comes.
    forty = extraction(
        header(
            doc_number=read("TS-RC-40"),
            supply_amount=read("40000"),
            tax_amount=read("4000"),
            total_amount=read("44000"),
        ),
        [line(qty=read("40"), amount=read("40000"))],
    )
    steps: list[Mapping[str, JsonValue]] = [
        {"op": "process", "doc": "d1"},
        {"op": "approve", "doc": "d1", "reason": None},
        {"op": "process", "doc": "d2"},
        {"op": "approve", "doc": "d2", "reason": None},
        {"op": "approve", "doc": "d1", "reason": "다시"},
        {"op": "hold", "doc": "d1", "reason": "보류"},
        {"op": "process", "doc": "d3"},
        {"op": "approve", "doc": "d3", "reason": None},
        {"op": "hold", "doc": "d3", "reason": "초과"},
    ]
    over = extraction(
        header(
            doc_number=read("TS-RC-OV"),
            supply_amount=read("20000"),
            tax_amount=read("2000"),
            total_amount=read("22000"),
        ),
        [line(qty=read("20"), amount=read("20000"))],
    )
    run = run_in_process(
        tmp_path,
        steps,
        {"d1": [page(11)], "d2": [page(12)], "d3": [page(13)]},
        oracle={"d1": extraction(), "d2": forty, "d3": over},
    )
    (p1, a1, p2, a2, again, held_after, p3, a3, h3) = run.steps
    assert [s.outcome for s in run.steps] == [
        None,
        ActionOutcome.APPROVED,
        None,
        ActionOutcome.APPROVED,
        ActionOutcome.ALREADY_APPROVED,
        ActionOutcome.CONFLICT,
        None,
        ActionOutcome.NOT_APPROVABLE,
        ActionOutcome.HELD,
    ]
    assert [s.status for s in run.steps] == [
        DocStatus.REVIEW,
        DocStatus.APPROVED,
        DocStatus.REVIEW,
        DocStatus.APPROVED,
        DocStatus.APPROVED,
        DocStatus.APPROVED,
        DocStatus.REVIEW,
        DocStatus.REVIEW,
        DocStatus.HELD,
    ]
    # The approved document's result is its snapshot: the one its screen showed, unchanged
    # by the later approval of the same order line (T-APR 13).
    assert reconciled(a1) == reconciled(p1) == reconciled(again) == reconciled(held_after)
    assert reconciled(p1).summary.state is SummaryState.CLEAN
    # po_lines: the ledger after the step (K15). 60, then 40 more against the 100 ordered.
    assert _po_line(p1) == PoLineState(po_line="PO-1001#1", remaining="100", over_qty="0")
    assert _po_line(a1) == PoLineState(po_line="PO-1001#1", remaining="40", over_qty="0")
    r8 = line_rule(reconciled(p2), RuleId.R8)
    assert (r8.result, r8.detail.remaining_before, r8.detail.remaining_after) == (
        RuleResult.MATCH,
        "40",
        "0",
    )
    assert _po_line(a2) == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="0")
    assert reconciled(a2) == reconciled(p2)
    # 20 more against nothing remaining: over the 10 % tolerance (10), needs a reason; the
    # approve step without one is not_approvable and writes nothing, the hold allocates none.
    assert reconciled(p3).summary.state is SummaryState.NEEDS_REVIEW
    assert reconciled(a3) == reconciled(p3)
    assert reconciled(h3) == reconciled(p3)
    assert _po_line(h3) == PoLineState(po_line="PO-1001#1", remaining="0", over_qty="0")


def test_approve_and_hold_of_a_failed_read(app_db: Path, tmp_path: Path) -> None:
    steps: list[Mapping[str, JsonValue]] = [
        {"op": "process", "doc": "d1"},
        {"op": "approve", "doc": "d1", "reason": "읽기 실패"},
        {"op": "hold", "doc": "d1", "reason": "읽기 실패"},
    ]
    run = run_in_process(
        tmp_path,
        steps,
        {"d1": [page(14)]},
        mode=OracleMode.NONE,
        extractor=FakeExtractor(FakeOutcome.TIMEOUT),
    )
    _process, refused, held = run.steps
    assert (refused.outcome, refused.status) == (
        ActionOutcome.NOT_APPROVABLE,
        DocStatus.READ_FAILED,
    )
    # K26: held after a failed read, the step shows the failure and no result.
    assert (held.outcome, held.status) == (ActionOutcome.HELD, DocStatus.HELD)
    assert held.failure is not None
    assert held.failure.kind is FailureKind.TIMEOUT
    assert (held.extraction, held.reconcile) == (None, None)


def test_approve_and_hold_of_a_not_target_document(app_db: Path, tmp_path: Path) -> None:
    run = run_in_process(
        tmp_path,
        [
            {"op": "process", "doc": "q1"},
            {"op": "approve", "doc": "q1", "reason": "대상 아님"},
            {"op": "hold", "doc": "q1", "reason": "대상 아님"},
        ],
        {"q1": [page(15)]},
        oracle={"q1": other_doc()},
    )
    _process, refused, held = run.steps
    assert (refused.outcome, refused.status) == (ActionOutcome.NOT_APPROVABLE, DocStatus.NOT_TARGET)
    assert (held.outcome, held.status) == (ActionOutcome.HELD, DocStatus.HELD)
    assert held.extraction == other_doc()
    assert reconciled(held).route is Route.NOT_TARGET
    assert [b.code for b in reconciled(held).summary.blocking] == [BlockingCode.NOT_TARGET]


# --- --oracle-before-last and reading with the configured extractor ------------------------


@pytest.mark.parametrize("given_last", [False, True])
def test_oracle_before_last(app_db: Path, tmp_path: Path, given_last: bool) -> None:
    fake = FakeExtractor()
    oracle = {"d1": extraction()} | ({"d2": extraction()} if given_last else {})
    run = run_in_process(
        tmp_path,
        [{"op": "process", "doc": "d1"}, {"op": "process", "doc": "d2"}],
        {"d1": [page(1)], "d2": [page(2), page(3)]},
        oracle=oracle,
        mode=OracleMode.BEFORE_LAST,
        extractor=fake,
    )
    assert run.run.oracle is OracleMode.BEFORE_LAST
    first, last = run.steps
    assert first.extraction == extraction()
    # The last document was read by the configured extractor, which got its page images
    # and the options, nothing else.
    assert [(call.pages, call.opts) for call in fake.received] == [
        ([page(2), page(3)], ExtractOptions(doc_type_hint=None, max_long_edge=2296))
    ]
    assert last.extraction is not None
    assert last.extraction.header.doc_number.value is not None
    assert last.extraction.header.doc_number.value.startswith("FAKE-")


def test_a_failed_read_and_a_refused_write(
    app_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = run_in_process(
        tmp_path,
        [
            {"op": "process", "doc": "d1"},
            {"op": "choose", "doc": "d1", "kind": "item", "target": "p1-1", "value": "EX-100"},
        ],
        {"d1": [page(1)]},
        mode=OracleMode.NONE,
        extractor=FakeExtractor(FakeOutcome.TIMEOUT),
    )
    assert run.run.oracle is OracleMode.NONE
    for step in run.steps:
        # K26: a read_failed document has its failure and no reconcile result.
        assert step.status is DocStatus.READ_FAILED
        assert step.failure is not None
        assert step.failure.kind is FailureKind.TIMEOUT
        assert (step.extraction, step.reconcile) == (None, None)
    assert "step 2 (choose d1): refused" in capsys.readouterr().err


def test_a_write_to_a_line_the_read_did_not_give_is_refused(
    app_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Read by the configured extractor (the fake one gives one line per page, p1-1): a step
    # naming p1-2 is refused at run time; with --oracle it would be an input error.
    run = run_in_process(
        tmp_path,
        [
            {"op": "process", "doc": "d1"},
            {"op": "confirm_qty", "doc": "d1", "line_id": "p1-2", "qty": "40"},
            {"op": "confirm_qty", "doc": "d1", "line_id": "p1-1", "qty": "40"},
        ],
        {"d1": [page(1)]},
        mode=OracleMode.NONE,
        extractor=FakeExtractor(),
    )
    before, refused, written = (reconciled(s) for s in run.steps)
    assert refused == before
    assert written.input_hashes.confirmed != before.input_hashes.confirmed
    assert "step 2 (confirm_qty d1): refused" in capsys.readouterr().err


def test_a_run_that_stops_publishes_nothing(app_db: Path, tmp_path: Path) -> None:
    # Nine pages: the upload refuses the document (5.9: at most 8).
    folder, oracle_dir = write_case(
        tmp_path,
        steps=[{"op": "process", "doc": "d1"}],
        pages={"d1": [page(n) for n in range(9)]},
        oracle={"d1": extraction()},
    )
    files = read_case(folder, oracle_dir, OracleMode.ALL)
    out = tmp_path / "out"
    with pytest.raises(RunCaseError, match="upload refused"):
        run_case(files, world(), FAKE, None, out, level=Level.SCAN, commit="unknown")
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")] == []


def test_a_folder_that_does_not_read_back_is_not_published(tmp_path: Path) -> None:
    from mda.batch import BatchError, publish

    out = tmp_path / "out"
    with pytest.raises(BatchError, match="does not read back"):
        publish({"run.json": "{}"}, out, verify=load_run_dir)
    assert list(tmp_path.iterdir()) == []


# --- the given result is an extractor for one read ---------------------------------------


def test_given_result_answers_one_read_of_its_pages() -> None:
    result = extraction()
    pages = [page(1), page(2)]
    opts = ExtractOptions(doc_type_hint=None, max_long_edge=2296)
    given = GivenResult(result, b"raw", page_list_sha256(pages))
    other = given.extract([page(3)], opts)
    assert isinstance(other, Failure)
    assert other.kind is FailureKind.PROVIDER_ERROR
    answer = given.extract(pages, opts)
    assert isinstance(answer, Success)
    assert (answer.result, answer.raw_response) == (result, b"raw")
    again = given.extract(pages, opts)
    assert isinstance(again, Failure)


# --- reading the case input --------------------------------------------------------------

PROCESS = {"op": "process", "doc": "d1"}
ITEM_P1_2: dict[str, JsonValue] = {"doc": "d1", "kind": "item", "target": "p1-2", "value": "EX-100"}


def bad_case(root: Path, problem: str) -> tuple[Path, Path | None, OracleMode]:
    pages: dict[str, list[bytes]] = {"d1": [page(1)]}
    steps: list[Mapping[str, JsonValue]] = [PROCESS]
    oracle: dict[str, ExtractionResult] | None = {"d1": extraction()}
    mode = OracleMode.ALL
    match problem:
        case "processed twice":
            steps = [PROCESS, PROCESS]
        case "named before processed":
            steps = [{"op": "edit", "doc": "d1", "path": "header.po_number", "value": "x"}, PROCESS]
        case "no oracle result":
            oracle = {}
        case "no oracle result for an earlier document":
            pages["d2"] = [page(2)]
            steps = [PROCESS, {"op": "process", "doc": "d2"}]
            oracle = {"d2": extraction()}
            mode = OracleMode.BEFORE_LAST
        case "a folder of no step":
            pages["d9"] = [page(9)]
        case "a step of no folder":
            steps = [PROCESS, {"op": "process", "doc": "d2"}]
            oracle = {"d1": extraction(), "d2": extraction()}
        case "given result with a line on a page the document lacks":
            oracle = {"d1": extraction(lines=[line(2, 1)])}
        case "given result of kind other with a line":
            oracle = {"d1": extraction(doc_type=DocType.OTHER)}
        case "choice of a line the given result lacks":
            steps = [PROCESS, {"op": "choose", **ITEM_P1_2}]
        case "confirmed quantity of a line the given result lacks":
            steps = [PROCESS, {"op": "confirm_qty", "doc": "d1", "line_id": "p1-3", "qty": "4"}]
        case "edit of a line the given result lacks":
            steps = [PROCESS, {"op": "edit", "doc": "d1", "path": "line:p2-1.qty", "value": "4"}]
        case "a line the earlier given result lacks, before last":
            pages["d2"] = [page(2)]
            steps = [PROCESS, {"op": "choose", **ITEM_P1_2}, {"op": "process", "doc": "d2"}]
            mode = OracleMode.BEFORE_LAST
        case (
            "a page gap"
            | "case_input extra key"
            | "oracle not a result"
            | "oracle stray file"
            | "steps listed twice"
            | "a key repeated in a step"
        ):
            pass
        case _:
            raise AssertionError(problem)
    folder, oracle_dir = write_case(root, steps=steps, pages=pages, oracle=oracle)
    if problem == "a page gap":
        (folder / "docs" / "d1" / "p3.png").write_bytes(page(3))
    if problem == "case_input extra key":
        text = (folder / "case_input.yaml").read_text(encoding="utf-8")
        (folder / "case_input.yaml").write_text(text + "tags: [normal]\n", encoding="utf-8")
    if problem == "steps listed twice":
        # A second "steps:" would replace the first without a word in plain PyYAML.
        text = (folder / "case_input.yaml").read_text(encoding="utf-8")
        (folder / "case_input.yaml").write_text(text + "steps: []\n", encoding="utf-8")
    if problem == "a key repeated in a step":
        text = (folder / "case_input.yaml").read_text(encoding="utf-8")
        text = text.replace("doc: d1\n", "doc: d1\n  doc: d9\n", 1)
        (folder / "case_input.yaml").write_text(text, encoding="utf-8")
    if oracle_dir is not None and problem == "oracle not a result":
        (oracle_dir / "d1.json").write_text('{"schema_version": "1"}', encoding="utf-8")
    if oracle_dir is not None and problem == "oracle stray file":
        (oracle_dir / "notes.txt").write_text("x", encoding="utf-8")
    return folder, oracle_dir, mode


@pytest.mark.parametrize(
    "problem",
    [
        "processed twice",
        "named before processed",
        "no oracle result",
        "no oracle result for an earlier document",
        "a folder of no step",
        "a step of no folder",
        "a page gap",
        "case_input extra key",
        "oracle not a result",
        "oracle stray file",
        "steps listed twice",
        "a key repeated in a step",
        "given result with a line on a page the document lacks",
        "given result of kind other with a line",
        "choice of a line the given result lacks",
        "confirmed quantity of a line the given result lacks",
        "edit of a line the given result lacks",
        "a line the earlier given result lacks, before last",
    ],
)
def test_case_input_problems(tmp_path: Path, problem: str) -> None:
    folder, oracle_dir, mode = bad_case(tmp_path, problem)
    with pytest.raises(CaseInputError) as refused:
        read_case(folder, oracle_dir, mode)
    if problem in {"steps listed twice", "a key repeated in a step"}:
        # Refused for the repeated key itself, not for what the last value would leave.
        assert "duplicate key" in str(refused.value)


def test_a_document_read_by_the_extractor_is_not_checked_against_steps(tmp_path: Path) -> None:
    # --oracle-before-last: the last document is the model's to read, so a step naming a
    # line its oracle file lacks (or a file it does not have) is no input error; the write
    # is refused at run time if the read lacks the line.
    folder, oracle_dir = write_case(
        tmp_path,
        steps=[PROCESS, {"op": "process", "doc": "d2"}, {"op": "choose", **ITEM_P1_2, "doc": "d2"}],
        pages={"d1": [page(1)], "d2": [page(2)]},
        oracle={"d1": extraction(), "d2": extraction(lines=[line(2, 1)])},
    )
    files = read_case(folder, oracle_dir, OracleMode.BEFORE_LAST)
    assert files.oracle_for("d2") is None


@pytest.mark.parametrize(
    "text",
    [
        "a:\n  <<: {x: 1, x: 2}\n",
        "a:\n  <<: {x: 1}\n  <<: {y: 2}\n",
        "steps: &listed\n  - {op: process, doc: d1}\n",
        "a: &one 1\nb: *one\n",
        "b: *one\n",
    ],
    ids=[
        "a merge with a repeated key",
        "two merges",
        "an anchored step list",
        "an alias",
        "a bare alias",
    ],
)
def test_yaml_merge_keys_anchors_and_aliases_are_refused(tmp_path: Path, text: str) -> None:
    source = tmp_path / "x.yaml"
    source.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"not accepted|undefined alias"):
        read_yaml(source)


def test_plain_yaml_reads(tmp_path: Path) -> None:
    source = tmp_path / "x.yaml"
    source.write_text("'<<': 1\na: {b: [1, 2], c: d}\n", encoding="utf-8")
    assert read_yaml(source) == {"<<": 1, "a": {"b": [1, 2], "c": "d"}}


def test_a_case_input_with_an_anchor_is_refused(tmp_path: Path) -> None:
    folder, oracle_dir = write_case(
        tmp_path, steps=[PROCESS], pages={"d1": [page(1)]}, oracle={"d1": extraction()}
    )
    text = (folder / "case_input.yaml").read_text(encoding="utf-8")
    (folder / "case_input.yaml").write_text(
        text.replace("steps:", "steps: &s", 1), encoding="utf-8"
    )
    with pytest.raises(CaseInputError, match="anchors"):
        read_case(folder, oracle_dir, OracleMode.ALL)


def test_approve_and_hold_steps_are_read() -> None:
    # WI-011: a case with approve and hold steps is no longer refused (exit 3 is gone).
    folder = EXAMPLE_LAYOUT / "case_input"
    files = read_case(folder, EXAMPLE_LAYOUT / "oracle", OracleMode.ALL)
    assert [step.op.value for step in files.case.steps][2:5] == ["approve", "process", "hold"]


def test_the_last_documents_oracle_file_is_not_needed(tmp_path: Path) -> None:
    folder, oracle_dir = write_case(
        tmp_path,
        steps=[PROCESS, {"op": "process", "doc": "d2"}],
        pages={"d1": [page(1)], "d2": [page(2)]},
        oracle={"d1": extraction()},
    )
    files = read_case(folder, oracle_dir, OracleMode.BEFORE_LAST)
    assert (files.oracle_for("d1"), files.oracle_for("d2")) != (None, None)
    assert files.oracle_for("d2") is None


# --- as a process --------------------------------------------------------------------------


def clean_env(tmp_path: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MDA_") and k != "DJANGO_SETTINGS_MODULE"
    }
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env["TMPDIR"] = str(tmpdir)
    return env


def run_mda(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(MDA), "run-case", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def app_world_case(
    root: Path, *, distinct_pages: bool = False
) -> tuple[Path, Path, dict[str, JsonValue]]:
    """A two-document case over the application's world: an initial purchase order of a
    supplier of that world, a delivery note against it and a second note of the same file
    (with ``distinct_pages``, of the same content in another page image)."""
    app_world = read_world_file(WORLD_FILE)
    supplier = next(p for p in app_world.partners if p.is_supplier)
    item = app_world.items[0]
    initial: dict[str, JsonValue] = {
        "purchase_orders": [
            {
                "number": "PO-TEST-0001",
                "partner": supplier.biz_no,
                "order_date": "2026-11-02",
                "closed": False,
                "lines": [
                    {
                        "line_no": 1,
                        "item": item.code,
                        "unit": item.base_unit,
                        "qty": "100",
                        "unit_price": "45",
                        "due_date": None,
                        "initial_received_qty": "0",
                    }
                ],
            }
        ],
        "price_lists": [],
    }
    note = extraction(
        header(
            supplier_biz_no=read(supplier.biz_no),
            buyer_biz_no=read(app_world.company.biz_no),
            po_number=read("PO-TEST-0001"),
            supply_amount=read_ev("2700", "2,700"),
            tax_amount=read_ev("270", "270"),
            total_amount=read_ev("2970", "2,970"),
        ),
        [
            line(
                item_code=read(item.code),
                item_name=read(item.name),
                spec=read(item.spec),
                unit=read(item.base_unit),
                qty=read("60"),
                unit_price=read("45"),
                amount=read_ev("2700", "2,700"),
            )
        ],
    )
    big = png((1624, 2296), 7)
    folder, oracle_dir = write_case(
        root,
        steps=[
            {"op": "process", "doc": "w3k8p"},
            {"op": "confirm_qty", "doc": "w3k8p", "line_id": "p1-1", "qty": "60"},
            {"op": "process", "doc": "r5t2v"},
        ],
        pages={"w3k8p": [big], "r5t2v": [png((1624, 2296), 8) if distinct_pages else big]},
        initial=initial,
        oracle={"w3k8p": note, "r5t2v": note},
    )
    assert oracle_dir is not None
    return folder, oracle_dir, initial


def test_run_case_command_round_trip(tmp_path: Path) -> None:
    from mdcontract.case import InitialState

    folder, oracle_dir, initial = app_world_case(tmp_path)
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "replay", "prompt": "v1"}', encoding="utf-8")
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    env = clean_env(tmp_path) | {"MDA_DATA_DIR": str(decoy), "DJANGO_SETTINGS_MODULE": "no.such"}
    out = tmp_path / "out"
    args = ["--level", "scan", "--config", str(config), "--out", str(out)]
    done = run_mda([str(folder), *args, "--oracle", str(oracle_dir)], env)
    assert done.returncode == 0, done.stderr
    run = load_run_dir(out)
    assert (run.run.level, run.run.oracle, run.run.case_id) == (
        Level.SCAN,
        OracleMode.ALL,
        "k7x2m9",
    )
    assert run.run.config == {"extractor": "replay", "prompt": "v1"}
    assert run.run.config_id == parse_config({"extractor": "replay", "prompt": "v1"}).config_id
    assert [s.status for s in run.steps] == [DocStatus.REVIEW] * 3
    first, confirmed, copy = (reconciled(s) for s in run.steps)
    assert first.summary.state is SummaryState.CLEAN
    assert confirmed.summary.state is SummaryState.CLEAN  # confirmed 60 = q 60
    assert results(copy)["R10"] is RuleResult.MISMATCH  # the same file
    app_world = read_world_file(WORLD_FILE)
    master = MasterSnapshot.from_world(app_world, InitialState.model_validate(initial))
    assert first.input_hashes.master == sha256_json(master.canonical())
    assert len(run.steps[0].po_lines) == sum(len(o.lines) for o in master.world.purchase_orders)
    # Its own temporary folder is gone; the data folder variable was ignored.
    assert list((tmp_path / "tmpdir").iterdir()) == []
    assert list(decoy.iterdir()) == []


@pytest.mark.parametrize("before_last", [False, True])
def test_run_case_command_with_the_configured_extractor(tmp_path: Path, before_last: bool) -> None:
    folder, oracle_dir, _initial = app_world_case(tmp_path)
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
    if before_last:
        args += ["--oracle", str(oracle_dir), "--oracle-before-last"]
    done = run_mda(args, clean_env(tmp_path))
    assert done.returncode == 0, done.stderr
    run = load_run_dir(out)
    assert run.run.oracle is (OracleMode.BEFORE_LAST if before_last else OracleMode.NONE)
    first, _confirmed, last = run.steps
    numbers = [
        None if s.extraction is None else s.extraction.header.doc_number.value
        for s in (first, last)
    ]
    # The fake extractor's documents are numbered FAKE-<page hash prefix>.
    assert numbers[1] is not None
    assert numbers[1].startswith("FAKE-")
    assert (numbers[0] is not None and numbers[0].startswith("FAKE-")) is not before_last


def test_run_case_command_refusals_write_nothing(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "fake"}', encoding="utf-8")
    env = clean_env(tmp_path)
    out = tmp_path / "out"
    base = ["--level", "clean", "--config", str(config), "--out", str(out)]
    layout = str(EXAMPLE_LAYOUT / "case_input")
    oracle = ["--oracle", str(EXAMPLE_LAYOUT / "oracle")]
    # The example's initial state (approve and hold steps included, no longer exit 3) does
    # not fit the application's world: 4.
    done = run_mda([layout, *base, *oracle], env)
    assert done.returncode == 4, done.stderr
    assert "initial_state" in done.stderr
    # --oracle-before-last without --oracle: 2.
    assert run_mda([layout, *base, "--oracle-before-last"], env).returncode == 2
    # A configuration that does not parse: 2.
    bad_config = tmp_path / "bad.json"
    bad_config.write_text('{"extractor": "fake", "temperature": 0}', encoding="utf-8")
    bad = ["--level", "clean", "--config", str(bad_config), "--out", str(out)]
    assert run_mda([layout, *bad, *oracle], env).returncode == 2
    # A level that is not clean or scan: 2.
    assert run_mda([layout, *base[2:], "--level", "dirty", *oracle], env).returncode == 2
    assert not out.exists()
    # An --out that exists, whatever it is: 2, and it is left as it was.
    out.mkdir()
    (out / "keep.txt").write_text("x", encoding="utf-8")
    done = run_mda([layout, *base, *oracle], env)
    assert done.returncode == 2
    assert "nothing written" in done.stderr
    assert [p.name for p in out.iterdir()] == ["keep.txt"]


def test_run_case_command_refuses_a_case_input_that_cannot_run(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "fake"}', encoding="utf-8")
    env = clean_env(tmp_path)
    out = tmp_path / "out"
    base = ["--level", "clean", "--config", str(config), "--out", str(out)]
    # The test world's partner is not in the application's world: initial_state_errors.
    folder, oracle_dir = write_case(
        tmp_path / "a",
        steps=[PROCESS],
        pages={"d1": [page(1)]},
        oracle={"d1": extraction()},
    )
    done = run_mda([str(folder), *base, "--oracle", str(oracle_dir)], env)
    assert done.returncode == 4
    assert "initial_state" in done.stderr
    # A repeated key, and a given result the steps do not fit: 4.
    for problem in ("steps listed twice", "choice of a line the given result lacks"):
        bad_folder, bad_oracle, _mode = bad_case(tmp_path / problem.replace(" ", "-"), problem)
        assert bad_oracle is not None
        done = run_mda([str(bad_folder), *base, "--oracle", str(bad_oracle)], env)
        assert done.returncode == 4, (problem, done.stderr)
        assert ("duplicate key" in done.stderr) is (problem == "steps listed twice")
    # An oracle file missing: 4.
    app_folder, app_oracle, _initial = app_world_case(tmp_path / "b")
    (app_oracle / "r5t2v.json").unlink()
    done = run_mda([str(app_folder), *base, "--oracle", str(app_oracle)], env)
    assert done.returncode == 4
    assert "r5t2v" in done.stderr
    assert not out.exists()
    assert list((tmp_path / "tmpdir").iterdir()) == []


def _price_row(start: str, end: str) -> dict[str, JsonValue]:
    """A price list row of a customer of the test world."""
    return {
        "partner": K,
        "item": "EX-100",
        "unit": "EA",
        "unit_price": "1000",
        "valid_from": start,
        "valid_to": end,
    }


@pytest.mark.parametrize(
    ("in_world", "added", "message"),
    [
        # The world's own rows among themselves: MasterSnapshot finds it.
        (
            [_price_row("2026-01-01", "2026-06-30"), _price_row("2026-06-30", "2026-12-31")],
            [],
            f"price list row 2 ({K} EX-100): period 2026-06-30..2026-12-31 overlaps "
            "2026-01-01..2026-06-30",
        ),
        (
            [_price_row("2026-01-01", "2026-06-30") | {"unit": "GALLON"}],
            [],
            "neither the base unit",
        ),
        ([_price_row("2026-01-01", "2026-06-30") | {"item": "EX-999"}], [], "no item"),
        # An added row against the world's: the contract's initial_state_errors finds it.
        (
            [_price_row("2026-01-01", "2026-06-30")],
            [_price_row("2026-06-30", "2026-12-31")],
            "overlaps 2026-01-01..2026-06-30 in the world",
        ),
    ],
)
def test_run_case_refuses_price_lists_that_break_the_invariants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    in_world: list[dict[str, JsonValue]],
    added: list[dict[str, JsonValue]],
    message: str,
) -> None:
    source = tmp_path / "world.yaml"
    text = yaml.safe_dump(world().model_dump(mode="json") | {"price_lists": in_world})
    source.write_text(text, encoding="utf-8")
    monkeypatch.setattr(case_files, "WORLD_FILE", source)
    folder, oracle_dir = write_case(
        tmp_path / "case",
        steps=[PROCESS],
        pages={"d1": [page(1)]},
        initial={"purchase_orders": [], "price_lists": list[JsonValue](added)},
        oracle={"d1": extraction()},
    )
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
    assert main(["run-case", *args, "--oracle", str(oracle_dir)]) == 4
    error = capsys.readouterr().err
    assert error.startswith("mda run-case: initial_state: ")
    assert message in error
    assert error.endswith("; nothing written\n")
    assert not out.exists()


def test_an_edit_step_is_stored_as_the_case_gives_it(tmp_path: Path, app_db: Path) -> None:
    """The step's text as it stands: the comparison the screen asks for (a browser changes
    line breaks) is not made. Two notes alike down to a number with a CRLF: R10 suspects the
    second; its number written with a line feed is another number (5.4: only the spaces
    around it are removed), so R10 no longer does."""
    result = extraction(header(doc_number=read("A\r\nB")))
    output = run_in_process(
        tmp_path,
        [
            {"op": "process", "doc": "d1"},
            {"op": "process", "doc": "d2"},
            {"op": "edit", "doc": "d2", "path": "header.doc_number", "value": "A\nB"},
        ],
        {"d1": [page(1)], "d2": [page(2)]},
        oracle={"d1": result, "d2": result},
    )
    found = []
    for step in output.steps[1:]:
        assert step.reconcile is not None
        found.append(results(step.reconcile)["R10"])
    assert found == [RuleResult.HUMAN, RuleResult.MATCH]
