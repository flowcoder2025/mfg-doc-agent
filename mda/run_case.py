"""``mda run-case``: run one case input on an empty database and write a run folder
(plan 5.2, ``docs/RUN_CASE.md``).

``run_case`` takes a checked case (``mda.case_files.read_case``), the world, the
configuration and the extractor, and expects an empty, migrated database and data folder
(``mda.cli`` makes a temporary one per run). It loads the world with the case's initial
state (``mda.master.load_master``), runs the steps in order and publishes the run folder:

* process: the document's page images go through ``mda.jobs.upload`` as ``p<n>.png`` and
  the read through ``mda.jobs.run_pending``, as in ``extract-batch``. A document given in
  the oracle folder is read by a ``GivenResult`` made for that one read; the others by the
  configured extractor. Either way the job, the ``Extraction`` version, the status change
  and the events are those of a real read.
* choose, edit, confirm_qty: ``mda.review_writes`` (the functions the screen calls). A
  write those functions refuse (a line the read did not give, a document whose read
  failed) leaves the document as it was; the step's output shows that state and the
  refusal is reported on standard error. The run goes on.
* approve, hold: ``mda.ledger.approve`` and ``hold`` (the functions the screen calls), with
  the ``row_version`` and digest of the document's review screen opened right before the
  step (``mda.review_inputs.review_view``, K27). Their result is the step's ``outcome``.
* After every step, ``step-<n>.json`` (``StepOutput``): the acted-on document's status, its
  newest extraction or its read failure, its reconciliation
  (``mda.review_inputs.reconcile_document``: the decision snapshot of an approved or held
  document; none for a failed read, K26), the outcome of an approve or hold step, and every
  purchase order line's remaining and over quantities from the ledger now (K15). The
  process step of a document the local extractor read also holds how the read went
  (``mda.batch.read_stats``); ``extract_stats`` is null in every other step.
* ``raw-<doc_id>.json`` (``RawResponses``, ``mda.rawfiles``, as ``extract-batch`` writes
  it) for every document the configured extractor read; none for a document given with
  ``--oracle``.

Every output file is built through the contract's shapes in memory, written to a hidden
folder, read back with ``mdcontract.layout.load_run_dir`` and only then renamed to
``--out`` (``mda.batch.publish``). A run that stops on the way publishes nothing.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import assert_never

import mdcontract
from mdcontract.case import (
    ApproveStep,
    ChooseStep,
    ConfirmQtyStep,
    EditStep,
    HoldStep,
    ProcessStep,
)
from mdcontract.enums import ActionOutcome, DocStatus, FailureKind, Level, RunCommand
from mdcontract.extraction import ExtractionResult
from mdcontract.layout import load_run_dir
from mdcontract.run import (
    RUN_FILE,
    DocOutput,
    ExtractStats,
    PageHash,
    RunInfo,
    RunOutput,
    StepOutput,
    raw_file_name,
    step_file_name,
)
from mdcontract.run import Failure as ReadFailure
from mdcontract.world import WorldFile

from mda.batch import BatchError, doc_output, doc_raw_responses, publish, read_stats
from mda.case_files import CaseFiles, OracleDoc
from mda.config import AppConfig, ExtractorKind
from mda.digest import page_list_sha256
from mda.extract import ExtractOptions, Extractor, ExtractOutcome, Failure, Success
from mda.jobs import WorkerLock, data_dir, latest_version, run_pending, upload, worker_lock
from mda.ledger import approve, hold, outcome_of
from mda.master import MasterLoadError, load_master, master_snapshot
from mda.models import DecisionSnapshot, Document, Extraction, Job, JobStatus, Page
from mda.pages import UploadFile, UploadRejected
from mda.rawfiles import raw_text
from mda.review_inputs import allocated_sums, po_line_states, reconcile_document, review_view
from mda.review_writes import (
    WriteRefused,
    qty_from_text,
    write_choice,
    write_confirmed_qty,
    write_field_edit,
)

__all__ = ["RUN_CASE_ACTOR", "GivenResult", "RunCaseError", "given_read_config", "run_case"]

RUN_CASE_ACTOR = "run-case"


class RunCaseError(RuntimeError):
    """The run stopped; nothing was published."""


class GivenResult:
    """An extractor that answers one read with a given extraction result (``--oracle``).

    Made for one document's read: it holds the result, the bytes of its file (stored as
    the raw response, as for any read) and the page-list hash of the pages it was made
    for. It answers the first call whose pages have that hash and refuses any other call
    with a ``provider_error`` failure, so it can never answer for another document. It
    receives the page images and the options, like every extractor, and nothing else.
    """

    __slots__ = ("_answered", "_key", "_raw", "_result")

    def __init__(self, result: ExtractionResult, raw: bytes, key: str) -> None:
        self._result = result
        self._raw = raw
        self._key = key
        self._answered = False

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        if self._answered or page_list_sha256(pages) != self._key:
            return Failure(
                FailureKind.PROVIDER_ERROR, "no given result for these page images", None
            )
        self._answered = True
        return Success(self._result, self._raw, None, None)


def given_read_config(config: AppConfig) -> AppConfig:
    """The configuration as the job layer sees it for a read answered by ``GivenResult``.

    The same ``content`` and ``config_id`` (the job and the extraction record the run's
    configuration, as for any read), the same ``max_long_edge``, but never billable: no
    model is called, so the cost gate of the job layer (the cap check and the ledger,
    WI-008) has nothing to guard and must not refuse or charge the read. In this code
    ``AppConfig.billable`` follows the extractor kind alone, so the view of an external
    configuration names the replay kind (stored answers, never billed) and no external
    part (the provider fields of a failure stay empty, as ``GivenResult`` reports none).
    A document the configured extractor reads gets the configuration itself, so a model
    call goes through the gate as before."""
    if not config.billable:
        return config
    return replace(config, extractor=ExtractorKind.REPLAY, external=None)


@dataclass
class _Run:
    files: CaseFiles
    config: AppConfig
    extractor: Extractor | None
    lock: WorkerLock
    documents: dict[str, int]


def _stored_key(document: Document) -> str:
    """The page-list hash of the page images as stored (what the extractor receives)."""
    pages = Page.objects.filter(document=document).order_by("no")
    return page_list_sha256([(data_dir() / page.image_path).read_bytes() for page in pages])


def _process(run: _Run, doc: str) -> None:
    files = [UploadFile(f"p{n}.png", data) for n, data in enumerate(run.files.pages[doc], 1)]
    try:
        document = upload(files, actor=RUN_CASE_ACTOR)
    except UploadRejected as error:
        raise RunCaseError(f"{doc}: upload refused: {error}") from error
    run.documents[doc] = document.pk
    given: OracleDoc | None = run.files.oracle_for(doc)
    extractor: Extractor
    if given is not None:
        extractor = GivenResult(given.result, given.raw, _stored_key(document))
        config = given_read_config(run.config)
    elif run.extractor is not None:
        extractor = run.extractor
        config = run.config
    else:  # pragma: no cover - read_case gives every document an oracle result in mode all
        raise RunCaseError(f"{doc}: no extractor and no given result")
    done = run_pending(run.lock, extractor, config)
    if [result.document_id for result in done] != [document.pk]:
        raise RunCaseError(f"{doc}: expected one read of this document, ran {len(done)}")


def _write(run: _Run, number: int, step: ChooseStep | EditStep | ConfirmQtyStep) -> None:
    document_id = run.documents[step.doc]
    # K27's "a screen opened right before the step": the version it shows is the current one.
    seen = latest_version(Document.objects.get(pk=document_id))
    try:
        match step:
            case ChooseStep():
                write_choice(
                    document_id,
                    step.kind,
                    step.target,
                    step.value,
                    extraction_version=seen,
                    actor=RUN_CASE_ACTOR,
                )
            case EditStep():
                write_field_edit(
                    document_id,
                    step.path,
                    step.value,
                    extraction_version=seen,
                    actor=RUN_CASE_ACTOR,
                )
            case ConfirmQtyStep():
                qty = qty_from_text(step.qty)
                write_confirmed_qty(
                    document_id,
                    step.line_id,
                    qty,
                    extraction_version=seen,
                    actor=RUN_CASE_ACTOR,
                )
            case _:
                assert_never(step)
    except WriteRefused as error:
        note = f"step {number} ({step.op.value} {step.doc}): refused: {error}"
        print(f"mda run-case: {note}", file=sys.stderr)


def _decide(run: _Run, step: ApproveStep | HoldStep) -> ActionOutcome:
    """An approve or hold step: K27, the screen opened right before the step gives the
    ``row_version`` and digest, so a step meets no stale-screen conflict (a hold on a
    document whose status allows none is still a conflict, K25)."""
    screen = review_view(run.documents[step.doc])
    match step:
        case ApproveStep():
            # A document without a result (a failed read) has no digest; approve refuses it
            # for its status before the digest is looked at.
            digest = "" if screen.digest is None else screen.digest
            return outcome_of(
                approve(screen.document_id, screen.row_version, digest, step.reason, RUN_CASE_ACTOR)
            )
        case HoldStep():
            return outcome_of(
                hold(screen.document_id, screen.row_version, step.reason, RUN_CASE_ACTOR)
            )
        case _:
            assert_never(step)


def _read_output(doc: str, document: Document) -> DocOutput:
    """The document's newest extraction or its read failure, as ``extract-batch`` gives it,
    also for an approved or held document: an approved document and one held with a result
    show the newest extraction; one held after a failed read (its snapshot has no result,
    K26) shows the failure of its newest job."""
    status = DocStatus(document.status)
    if status not in {DocStatus.APPROVED, DocStatus.HELD}:
        return doc_output(doc, document)
    snapshot = DecisionSnapshot.objects.filter(document=document).first()
    if snapshot is None:
        raise BatchError(f"{doc}: {status.value} without a decision snapshot")
    if snapshot.result_json is not None:
        extraction = Extraction.objects.filter(document=document).order_by("-version").first()
        if extraction is None:
            raise BatchError(f"{doc}: {status.value} with a result but no extraction")
        result = ExtractionResult.model_validate_json(extraction.result_json)
        return DocOutput(doc=doc, extraction=result, failure=None)
    job = Job.objects.filter(document=document).order_by("-id").first()
    if job is None or job.status != JobStatus.FAILED.value or job.failure_kind is None:
        raise BatchError(f"{doc}: held without a result and without a failed read")
    failure = ReadFailure(kind=FailureKind(job.failure_kind), detail=job.failure_detail)
    return DocOutput(doc=doc, extraction=None, failure=failure)


def _stats(run: _Run, doc: str) -> ExtractStats | None:
    """How the read of a process step went; none for a document given with ``--oracle``."""
    if run.files.oracle_for(doc) is not None:
        return None
    try:
        return read_stats(doc, Document.objects.get(pk=run.documents[doc]), run.config)
    except BatchError as error:
        raise RunCaseError(str(error)) from error


def _step_output(
    run: _Run,
    number: int,
    step: ProcessStep | ChooseStep | EditStep | ConfirmQtyStep | ApproveStep | HoldStep,
    outcome: ActionOutcome | None,
    stats: ExtractStats | None = None,
) -> StepOutput:
    document = Document.objects.get(pk=run.documents[step.doc])
    try:
        read = _read_output(step.doc, document)
    except BatchError as error:
        raise RunCaseError(f"step {number}: {error}") from error
    master = master_snapshot()
    reconciled = None if read.extraction is None else reconcile_document(document.pk, master)
    numbers = [order.number for order in master.world.purchase_orders]
    try:
        return StepOutput(
            step=number,
            action=step,
            doc=step.doc,
            status=DocStatus(document.status),
            extraction=read.extraction,
            failure=read.failure,
            reconcile=reconciled,
            outcome=outcome,
            po_lines=po_line_states(master, allocated_sums(numbers)),
            extract_stats=stats,
        )
    except ValueError as error:  # the contract's checks of a step (K26 and the rest)
        raise RunCaseError(
            f"step {number}: the output does not fit the contract: {error}"
        ) from error


def _pages(documents: dict[str, int]) -> list[PageHash]:
    """Every stored page's SHA-256, in document id and page order."""
    return [
        PageHash(doc=doc, page=page.no, sha256=page.sha256)
        for doc in sorted(documents)
        for page in Page.objects.filter(document_id=documents[doc]).order_by("no")
    ]


def _raw_files(run: _Run) -> dict[str, str]:
    """``raw-<doc_id>.json`` (``RawResponses``) of every document the configured extractor
    read, built as ``extract-batch`` builds it (``mda.rawfiles``: the provider's responses
    of the document's read, no request, header or key). A document processed with a given
    result (``--oracle``) gets none: its "response" is the given file, which is not copied
    back into the run folder."""
    files: dict[str, str] = {}
    for doc, document_id in sorted(run.documents.items()):
        if run.files.oracle_for(doc) is not None:
            continue
        try:
            raws = doc_raw_responses(doc, Document.objects.get(pk=document_id))
        except BatchError as error:
            raise RunCaseError(str(error)) from error
        files[raw_file_name(doc)] = raw_text(raws)
    return files


def _check_folder(folder: Path) -> None:
    load_run_dir(folder)


def run_case(
    files: CaseFiles,
    world: WorldFile,
    config: AppConfig,
    extractor: Extractor | None,
    out_dir: Path,
    *,
    level: Level,
    commit: str,
) -> RunOutput:
    """Run the case on the current (empty) database and publish the run folder at
    ``out_dir``. ``extractor`` reads the documents not given in the oracle folder (None
    only when every document is given). Raises ``RunCaseError``; nothing is published
    then."""
    try:
        load_master(world, files.case.initial_state)
    except MasterLoadError as error:
        raise RunCaseError(f"master data: {error}") from error
    steps: list[StepOutput] = []
    with worker_lock() as lock:
        run = _Run(files, config, extractor, lock, documents={})
        for number, step in enumerate(files.case.steps, start=1):
            match step:
                case ProcessStep():
                    _process(run, step.doc)
                    stats = _stats(run, step.doc)
                    steps.append(_step_output(run, number, step, None, stats))
                case ChooseStep() | EditStep() | ConfirmQtyStep():
                    _write(run, number, step)
                    steps.append(_step_output(run, number, step, None))
                case ApproveStep() | HoldStep():
                    outcome = _decide(run, step)
                    steps.append(_step_output(run, number, step, outcome))
                case _:
                    assert_never(step)
    info = RunInfo(
        command=RunCommand.RUN_CASE,
        config_id=config.config_id,
        config=config.content,
        app_commit=commit,
        contract_version=mdcontract.__version__,
        level=level,
        case_id=files.case.case_id,
        oracle=files.mode,
        pages=_pages(run.documents),
    )
    output = RunOutput(run=info, steps=steps, docs=[])
    contents = {step_file_name(s.step): s.model_dump_json(indent=2) + "\n" for s in steps}
    contents.update(_raw_files(run))
    contents[RUN_FILE] = info.model_dump_json(indent=2) + "\n"
    try:
        publish(contents, out_dir, verify=_check_folder)
    except BatchError as error:
        raise RunCaseError(str(error)) from error
    return output
