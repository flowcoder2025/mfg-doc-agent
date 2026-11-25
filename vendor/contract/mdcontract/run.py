"""Run output shapes (RULES.md 5.2, 실행 결과).

A run folder written by the application holds::

    run.json              RunInfo
    step-<n>.json         StepOutput, one per case step (``mda run-case``)
    doc-<doc_id>.json     DocOutput, one per document (``mda extract-batch``)
    raw-<doc_id>.json     RawResponses, optional, at most one per document (both commands).
                          ``load_run_dir`` checks only its name; ``load_raw_responses``
                          reads it. The scorer never opens it.

``mdcontract.layout.load_run_dir`` reads such a folder into a ``RunOutput``. This module
reads no file itself (the import closure of the shape modules has no file module).
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue, model_validator

from ._types import Ident, NonEmptyText, Sha256Hex
from .case import ApproveStep, HoldStep, PoLineState, Step, approve_problems
from .enums import (
    APPROVE_OUTCOMES,
    HOLD_OUTCOMES,
    ActionOutcome,
    DocStatus,
    FailureKind,
    Level,
    OracleMode,
    Route,
    RunCommand,
    SummaryState,
)
from .extraction import ExtractionResult
from .reconcile_result import ReconcileResult

RUN_FILE = "run.json"
STEP_FILE_RE = re.compile(r"^step-([1-9][0-9]*)\.json$")
DOC_FILE_RE = re.compile(r"^doc-([A-Za-z0-9][A-Za-z0-9_-]*)\.json$")
RAW_FILE_RE = re.compile(r"^raw-([A-Za-z0-9][A-Za-z0-9_-]*)\.json$")

_STRICT = ConfigDict(extra="forbid", frozen=True)


def step_file_name(step: int) -> str:
    return f"step-{step}.json"


def doc_file_name(doc: str) -> str:
    return f"doc-{doc}.json"


def raw_file_name(doc: str) -> str:
    return f"raw-{doc}.json"


class Failure(BaseModel):
    """A failed extraction. ``detail`` is free text from the application."""

    model_config = _STRICT

    kind: FailureKind
    detail: str


class ExtractStats(BaseModel):
    """How one document's read went. Optional; the local extractor fills it (5.3, 5.11).

    ``first_response_ok``: the first model response passed the shape and semantic checks.
    ``calls``: model calls made for the document, re-asks included.
    ``elapsed_ms``: wall time for the document, model loading and re-asks included.
    """

    model_config = _STRICT

    first_response_ok: bool
    calls: int
    elapsed_ms: int


class RawAttempt(BaseModel):
    """One provider call made to read a document.

    ``outcome`` is ``success`` for a call whose response was taken, else the
    ``Failure.kind`` value of that call. ``body`` is the body the provider returned, any
    JSON value, or null when there was none (a timeout, for example).
    """

    model_config = _STRICT

    outcome: Literal["success"] | FailureKind
    body: JsonValue


class RawResponses(BaseModel):
    """``raw-<doc_id>.json``: the model's raw responses for one document (plan 2장 결정 3).

    Optional, at most one per document, in the run folder of either command. ``attempts``
    lists every call made to read the document, re-asks and retries included, in order.

    The shape holds no request header, no key and no request body. Keeping them out is the
    application's job; the contract checks the shape only. The scorer does not read this
    file.
    """

    model_config = _STRICT

    doc: Ident
    attempts: list[RawAttempt]


class PageHash(BaseModel):
    model_config = _STRICT

    doc: Ident
    page: int
    sha256: Sha256Hex


class RunInfo(BaseModel):
    """``run.json``.

    ``config`` is the content of the ``--config`` file; the app computes ``config_id``
    from it. ``app_commit`` is ``unknown`` when the app runs outside git. ``level`` is the
    ``--level`` label of ``run-case`` (the case input folder holds pages of that level
    only). ``run_case`` has ``level`` and ``case_id``; ``extract_batch``
    has neither and its ``oracle`` is ``none``.
    """

    model_config = _STRICT

    command: RunCommand
    config_id: NonEmptyText
    config: dict[str, JsonValue]
    app_commit: NonEmptyText
    contract_version: NonEmptyText
    level: Level | None
    case_id: Ident | None
    oracle: OracleMode
    pages: list[PageHash]

    @model_validator(mode="after")
    def _by_command(self) -> RunInfo:
        if self.command is RunCommand.RUN_CASE and (self.level is None or self.case_id is None):
            raise ValueError("run_case records level and case_id")
        if self.command is RunCommand.EXTRACT_BATCH and (
            self.level is not None or self.case_id is not None or self.oracle is not OracleMode.NONE
        ):
            raise ValueError("extract_batch has no level, no case_id and oracle none")
        return self


class StepOutput(BaseModel):
    """``step-<n>.json``: the acted-on document after step ``step``.

    Exactly one of ``extraction`` and ``failure`` is set (K26):

    * with ``extraction``: ``reconcile`` is always present (for an approved or held
      document, its decision snapshot; for route not_target, the minimal blocked result);
      ``status`` is review, not_target, approved or held.
    * with ``failure`` (read failed): ``reconcile`` is null; ``status`` is read_failed, or
      held after a hold.

    ``outcome`` is set exactly for approve and hold. ``po_lines`` lists every purchase
    order line of the world and the initial state, sorted by number and line_no, from the
    ledger after the step (K15). ``extract_stats`` is optional.
    """

    model_config = _STRICT

    step: int
    action: Step
    doc: Ident
    status: DocStatus
    extraction: ExtractionResult | None
    failure: Failure | None
    reconcile: ReconcileResult | None
    outcome: ActionOutcome | None
    po_lines: list[PoLineState]
    extract_stats: ExtractStats | None = None

    @model_validator(mode="after")
    def _consistent(self) -> StepOutput:
        problems = step_output_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self


_WITH_EXTRACTION = frozenset(
    {DocStatus.REVIEW, DocStatus.NOT_TARGET, DocStatus.APPROVED, DocStatus.HELD}
)
_WITH_FAILURE = frozenset({DocStatus.READ_FAILED, DocStatus.HELD})
_NOT_APPROVABLE_STATUS = frozenset(
    {DocStatus.REVIEW, DocStatus.NOT_TARGET, DocStatus.READ_FAILED, DocStatus.HELD}
)


def step_output_problems(step: StepOutput) -> list[str]:
    """Pairings of status, extraction or failure, reconcile, route and outcome (K26, K9, K25)."""
    problems: list[str] = []
    if step.action.doc != step.doc:
        problems.append("doc must equal action.doc")
    if (step.extraction is None) == (step.failure is None):
        problems.append("exactly one of extraction and failure is set")
    if step.failure is not None:
        if step.reconcile is not None:
            problems.append("a failed read has no reconcile result (K26)")
        if step.status not in _WITH_FAILURE:
            problems.append(f"a failed read cannot have status {step.status.value}")
    if step.extraction is not None:
        if step.reconcile is None:
            problems.append("a document with an extraction has a reconcile result (K26)")
        if step.status not in _WITH_EXTRACTION:
            problems.append(f"a read document cannot have status {step.status.value}")
    rec = step.reconcile
    if rec is not None:
        if step.status in {DocStatus.REVIEW, DocStatus.APPROVED} and (
            rec.route is Route.NOT_TARGET
        ):
            problems.append(f"status {step.status.value} cannot have route not_target")
    if isinstance(step.action, ApproveStep):
        if step.outcome not in APPROVE_OUTCOMES:
            problems.append("approve needs an approve outcome")
    elif isinstance(step.action, HoldStep):
        if step.outcome not in HOLD_OUTCOMES:
            problems.append("hold needs a hold outcome")
    elif step.outcome is not None:
        problems.append(f"{step.action.op.value} has no outcome")
    if step.outcome in {ActionOutcome.APPROVED, ActionOutcome.ALREADY_APPROVED}:
        if step.status is not DocStatus.APPROVED:
            problems.append(f"outcome {step.outcome} needs status approved")
        if (
            step.outcome is ActionOutcome.APPROVED
            and rec is not None
            and rec.summary.state is SummaryState.BLOCKED
        ):
            problems.append("a blocked document cannot be approved")
    if isinstance(step.action, ApproveStep) and rec is not None:
        problems.extend(approve_problems(step.action.reason, rec.summary.state, step.outcome))
    if step.outcome is ActionOutcome.HELD and step.status is not DocStatus.HELD:
        problems.append("outcome held needs status held")
    if step.outcome is ActionOutcome.NOT_APPROVABLE and step.status not in _NOT_APPROVABLE_STATUS:
        problems.append(f"outcome not_approvable cannot leave status {step.status.value}")
    return problems


class DocOutput(BaseModel):
    """``doc-<doc_id>.json`` from ``extract-batch``: an extraction or a failure.

    ``extract_stats`` is optional.
    """

    model_config = _STRICT

    doc: Ident
    extraction: ExtractionResult | None
    failure: Failure | None
    extract_stats: ExtractStats | None = None

    @model_validator(mode="after")
    def _one_of(self) -> DocOutput:
        if (self.extraction is None) == (self.failure is None):
            raise ValueError("exactly one of extraction and failure is set")
        return self


class RunOutput(BaseModel):
    """A whole run folder (``run.json``, ``step-<n>.json``, ``doc-<doc_id>.json``).

    The optional ``raw-<doc_id>.json`` files are not part of it: ``load_run_dir`` checks only
    their names, and ``mdcontract.layout.load_raw_responses`` reads them.
    """

    model_config = _STRICT

    run: RunInfo
    steps: list[StepOutput]
    docs: list[DocOutput]

    @model_validator(mode="after")
    def _consistent(self) -> RunOutput:
        numbers = [step.step for step in self.steps]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ValueError("steps must be numbered 1..n without gaps")
        if self.run.command is RunCommand.RUN_CASE and self.docs:
            raise ValueError("a run_case folder has no doc-*.json files")
        if self.run.command is RunCommand.EXTRACT_BATCH and self.steps:
            raise ValueError("an extract_batch folder has no step-*.json files")
        return self
