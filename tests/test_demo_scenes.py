"""The six demonstration scenes (``data/demo/scene-1..6``: five inbound, one outbound) run end
to end by ``mda run-case`` with the replay configuration (``docs/REPLAY.md``,
``tests/replay/``), at both levels: exit 0 and a run folder ``load_run_dir`` reads.

Beyond that, each scene is checked only for what plan 7's T-E2E sentence for it says
(T-E2E 1 to 5; which scene is which follows from its steps and initial state). Nothing else
of the scene's steps is turned into an expected value here. WI-012 drives the inbound scenes
through the browser. Scene 6 is checked for its own approve step, whose reason is null: approved
means clean (5.8 step 4). Its T-E2E sentence (the screen and the export) is
``tests/test_browser.py``'s.
"""

from pathlib import Path
from typing import Final

import pytest
from mdcontract.case import CaseInput, EditStep
from mdcontract.enums import (
    ActionOutcome,
    Basis,
    CheckId,
    CheckResult,
    Route,
    RuleId,
    RuleResult,
)
from mdcontract.layout import load_run_dir
from mdcontract.reconcile_result import ReconcileResult
from mdcontract.run import RunOutput, StepOutput

from mda.case_files import read_yaml
from tests.test_run_case import clean_env, run_mda

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
DEMO: Final = REPO_ROOT / "data" / "demo"
PAGES: Final = REPO_ROOT / "data" / "dev"
REPLAY: Final = REPO_ROOT / "tests" / "replay"


def _case(scene: str) -> CaseInput:
    return CaseInput.model_validate(read_yaml(DEMO / scene / "case_input.yaml"))


def _case_folder(scene: str, level: str, root: Path) -> Path:
    """The scene's case input with each document's pages of ``level`` as
    ``docs/<doc_id>/p<n>.png``."""
    folder = root / "case"
    folder.mkdir()
    source = DEMO / scene / "case_input.yaml"
    (folder / "case_input.yaml").write_bytes(source.read_bytes())
    for doc in sorted({step.doc for step in _case(scene).steps}):
        target = folder / "docs" / doc
        target.mkdir(parents=True)
        for page in sorted((PAGES / doc / level).glob("p*.png")):
            (target / page.name).write_bytes(page.read_bytes())
    return folder


def _run(scene: str, level: str, root: Path) -> RunOutput:
    folder = _case_folder(scene, level, root)
    config = root / "config.json"
    config.write_text(f'{{"extractor": "replay", "replay_dir": "{REPLAY}"}}', encoding="utf-8")
    out = root / "out"
    args = [str(folder), "--level", level, "--config", str(config), "--out", str(out)]
    done = run_mda(args, clean_env(root))
    assert done.returncode == 0, done.stderr
    run = load_run_dir(out)
    assert [step.action for step in run.steps] == _case(scene).steps
    return run


def _result(step: StepOutput) -> ReconcileResult:
    assert step.reconcile is not None
    return step.reconcile


def _line_rule(result: ReconcileResult, rule: RuleId, line_id: str) -> RuleResult:
    (found,) = [r for r in result.line_rules if r.rule is rule and r.line_id == line_id]
    return found.result


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_1_the_rest_of_an_order(tmp_path: Path, level: str) -> None:
    # T-E2E 1: after the note of 60 (of 100 ordered) is approved, the note of 40 matches the
    # 40 that remain.
    run = _run("scene-1", level, tmp_path)
    assert run.steps[1].outcome is ActionOutcome.APPROVED
    second = _result(run.steps[2])
    (r8,) = [r for r in second.line_rules if r.rule is RuleId.R8]
    assert (r8.result, r8.detail.remaining_before) == (RuleResult.MATCH, "40")


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_2_boxes_against_pieces(tmp_path: Path, level: str) -> None:
    # T-E2E 2: a line whose unit is not its order line's unit is converted and matches.
    run = _run("scene-2", level, tmp_path)
    units = {
        f"{order.number}#{line.line_no}": line.unit
        for order in _case("scene-2").initial_state.purchase_orders
        for line in order.lines
    }
    step = run.steps[0]
    assert step.extraction is not None
    result = _result(step)
    converted = [
        link.line_id
        for link in result.links
        for line in step.extraction.lines
        if line.line_id == link.line_id and line.unit.value != units[link.po_line]
    ]
    assert converted
    for line_id in converted:
        assert _line_rule(result, RuleId.R7, line_id) is RuleResult.MATCH


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_3_a_line_amount_fixed_then_approved(tmp_path: Path, level: str) -> None:
    # T-E2E 3: the amount does not add up, so the line is pointed out; it is fixed and the
    # document approved. The line is the one the scene's edit step names.
    run = _run("scene-3", level, tmp_path)
    edit = run.steps[1].action
    assert isinstance(edit, EditStep)
    line_id = edit.path.split(".")[0].removeprefix("line:")
    first = _result(run.steps[0])
    assert [c.result for c in first.checks if c.check is CheckId.C1 and c.line_id == line_id] == [
        CheckResult.FAIL
    ]
    assert run.steps[-1].outcome is ActionOutcome.APPROVED


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_4_the_same_note_again_is_caught(tmp_path: Path, level: str) -> None:
    # T-E2E 4: the same delivery note uploaded again is caught (R10 is not a match).
    run = _run("scene-4", level, tmp_path)
    again = _result(run.steps[2])
    (r10,) = [r for r in again.header_rules if r.rule is RuleId.R10]
    assert r10.result is not RuleResult.MATCH


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_5_the_order_chosen_from_the_candidates(tmp_path: Path, level: str) -> None:
    # T-E2E 5: the order is not found, and a person picks it from the candidates.
    run = _run("scene-5", level, tmp_path)
    (before,) = [r for r in _result(run.steps[0]).header_rules if r.rule is RuleId.R3]
    (after,) = [r for r in _result(run.steps[1]).header_rules if r.rule is RuleId.R3]
    assert before.result is RuleResult.HUMAN
    assert (after.result, after.basis) == (RuleResult.MATCH, Basis.HUMAN)


@pytest.mark.parametrize("level", ["clean", "scan"])
def test_scene_6_a_customers_order_is_approved(tmp_path: Path, level: str) -> None:
    run = _run("scene-6", level, tmp_path)
    assert run.steps[-1].outcome is ActionOutcome.APPROVED
    assert all(_result(step).route is Route.OUTBOUND for step in run.steps)
    # Nothing is allocated: every order line is as it was before the approval (K15).
    assert run.steps[-1].po_lines == run.steps[0].po_lines
