"""Uploads, read jobs and the worker (plan 5.9, 4 "상태 전이").

Transitions made here, each with an ``Event``:

* upload: (none) -> queued, with a queued ``Job``;
* a worker claims a job: queued -> reading (job running), in one short
  transaction that is committed before the extractor is called;
* the read ends: reading -> review or not_target (job succeeded, a new
  ``Extraction`` version) or reading -> read_failed (job failed with its kind);
* re-read by a person: read_failed, not_target or review -> queued (a new job;
  from not_target a document kind must be chosen).

The worker holds an exclusive lock on ``<data folder>/worker.lock`` while it runs.
Only the holder turns jobs left running into ``interrupted`` failures.

The extractor is called outside any database transaction. On success the raw
response file is written first, then the ``Extraction``, the job's success and
the document's status in one transaction. A failure is stored on the job (with
its raw response file when the provider answered) and creates no ``Extraction``.

For a billable configuration (the external extractor) the cost ceiling is kept
here, the one layer every reader goes through (``extract-batch``, ``run-case``
and the web worker), right around the extractor call (``_call``, plan 12 K51): just
before the call the ledger named by ``MDA_COST_LEDGER`` is read, and at or above
``mda.cost.COST_CAP_USD`` the provider is not called and the job fails as
``provider_error`` ("cost cap"); a ledger that is missing or cannot be read fails
the same way ("cost ledger"). Just after the call, whatever its outcome, one line
with the tokens the extractor reports (all its calls, retries included) and their
cost is appended (also when the call is interrupted, with the tokens reported so
far). A line that cannot be written is printed to standard error for a person to
add, and the process makes no further billable call. Over 80 % of the cap, one
notice line goes to standard error.
"""

import fcntl
import os
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import assert_never

from django.conf import settings
from django.db import OperationalError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from mdcontract.enums import ChoiceKind, DocStatus, DocType, FailureKind, Flow
from mdcontract.extraction import ExtractionResult
from mdcontract.semantic import semantic_errors
from pydantic import JsonValue

from mda import cost
from mda.config import AppConfig
from mda.digest import sha256_hex
from mda.extract import Extractor, ExtractOutcome, Failure, ProviderMeta, Success
from mda.extract.external import ExternalExtractor
from mda.models import (
    Choice,
    ConfirmedQty,
    Document,
    Event,
    EventText,
    EventType,
    Extraction,
    FieldEdit,
    Job,
    JobStatus,
    Page,
)
from mda.pages import UploadFile, prepare_upload

WORKER_ACTOR = "worker"
LOCK_FILE = "worker.lock"
PAGES_DIR = "pages"
RESPONSES_DIR = "responses"
DOC_TARGET = "doc"
CHOOSABLE_DOC_TYPES = frozenset({DocType.DELIVERY_NOTE, DocType.PURCHASE_ORDER})
REREAD_FROM = frozenset({DocStatus.READ_FAILED, DocStatus.NOT_TARGET, DocStatus.REVIEW})
INTERRUPTED_DETAIL = "the worker running this job stopped before the result was saved"
# A transaction that records a job's end is tried this many times when the
# database reports a temporary error, waiting this long in between.
RECORD_ATTEMPTS = 5
_SURROGATES = (0xD800, 0xDFFF)
RECORD_WAIT_SECONDS = 0.5


def data_dir() -> Path:
    return Path(settings.DATA_DIR)


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temporary file: the file is synced,
    renamed into place, and then its folder is synced so the rename is durable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _with_retries[T](write: Callable[[], T]) -> T:
    """Run a recording transaction; on ``OperationalError`` (for example "database
    is locked") wait ``RECORD_WAIT_SECONDS`` and try again, ``RECORD_ATTEMPTS``
    times in all, then let the error through."""
    attempt = 1
    while True:
        try:
            return write()
        except OperationalError:
            if attempt >= RECORD_ATTEMPTS:
                raise
            attempt += 1
            time.sleep(RECORD_WAIT_SECONDS)


def _event(
    document: Document,
    actor: str,
    kind: EventType,
    before: DocStatus | None,
    after: DocStatus,
) -> Event:
    return Event.objects.create(
        actor=actor,
        document=document,
        type=kind.value,
        from_status=None if before is None else before.value,
        to_status=after.value,
    )


def _move(document: Document, actor: str, kind: EventType, after: DocStatus) -> Event:
    before = DocStatus(document.status)
    document.status = after.value
    document.row_version += 1
    document.save(update_fields=["status", "row_version"])
    return _event(document, actor, kind, before, after)


# --- upload --------------------------------------------------------------------------


def upload(files: Sequence[UploadFile], *, actor: str, flow: Flow | None = None) -> Document:
    """Store an upload as a queued document with one queued job.

    Raises ``mda.pages.UploadRejected`` before anything is stored. Page files are
    written before the database transaction and removed if it fails.
    """
    prepared = prepare_upload(files)
    folder_rel = f"{PAGES_DIR}/{uuid.uuid4().hex}"
    folder = data_dir() / folder_rel
    rels: list[str] = []
    try:
        for number, page in enumerate(prepared.pages, start=1):
            rel = f"{folder_rel}/p{number}.{page.extension}"
            write_atomic(data_dir() / rel, page.data)
            rels.append(rel)
        with transaction.atomic():
            last = Document.objects.order_by("-seq").values_list("seq", flat=True).first()
            document = Document.objects.create(
                seq=(last or 0) + 1,
                sha256=prepared.sha256,
                original_name=prepared.original_name,
                page_count=len(prepared.pages),
                flow=None if flow is None else flow.value,
                status=DocStatus.QUEUED.value,
            )
            Page.objects.bulk_create(
                Page(document=document, no=number, image_path=rel, sha256=page.sha256)
                for number, (rel, page) in enumerate(zip(rels, prepared.pages, strict=True), 1)
            )
            Job.objects.create(document=document, status=JobStatus.QUEUED.value, attempt=1)
            _event(document, actor, EventType.UPLOADED, None, DocStatus.QUEUED)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return document


# --- choices carried over, and the inputs of the current version ---------------------


def latest_version(document: Document) -> int:
    """The newest extraction version of the document, 0 when it has none."""
    found = (
        Extraction.objects.filter(document=document)
        .order_by("-version")
        .values_list("version", flat=True)
        .first()
    )
    return found or 0


def chosen_doc_type(document: Document) -> DocType | None:
    """The last ``doc_type`` choice of the document, from any extraction version
    (the only kind that carries over to a new version, plan 4)."""
    choice = (
        Choice.objects.filter(document=document, kind=ChoiceKind.DOC_TYPE.value)
        .order_by("-id")
        .first()
    )
    if choice is None or choice.value not in {t.value for t in CHOOSABLE_DOC_TYPES}:
        return None
    return DocType(choice.value)


@dataclass(frozen=True)
class VersionInputs:
    """What applies to the newest extraction version: its result, and the edits,
    choices and confirmed quantities made on that version, plus ``doc_type``
    choices made on earlier versions. Rows are in the order they were written."""

    version: int
    extraction: Extraction | None
    field_edits: list[FieldEdit]
    choices: list[Choice]
    confirmed: list[ConfirmedQty]


def current_inputs(document: Document) -> VersionInputs:
    version = latest_version(document)
    extraction = Extraction.objects.filter(document=document, version=version).first()
    return VersionInputs(
        version=version,
        extraction=extraction,
        field_edits=list(
            FieldEdit.objects.filter(document=document, extraction_version=version).order_by("id")
        ),
        choices=list(
            Choice.objects.filter(document=document)
            .filter(Q(extraction_version=version) | Q(kind=ChoiceKind.DOC_TYPE.value))
            .order_by("id")
        ),
        confirmed=list(
            ConfirmedQty.objects.filter(document=document, extraction_version=version).order_by(
                "id"
            )
        ),
    )


# --- re-read -------------------------------------------------------------------------


class RereadRefused(ValueError):
    pass


def reread(
    document_id: int,
    *,
    actor: str,
    doc_type: DocType | None = None,
    reason: str | None = None,
) -> Job:
    """Queue a new read of a document (read_failed, not_target or review -> queued).

    ``doc_type`` records a ``doc_type`` choice first; the worker passes the chosen
    kind to the extractor as ``doc_type_hint``. A not_target document needs a
    chosen kind (now or earlier). Raises ``RereadRefused`` and writes nothing
    otherwise.
    """
    if doc_type is not None and doc_type not in CHOOSABLE_DOC_TYPES:
        raise RereadRefused(f"a document kind choice must be one of {sorted(CHOOSABLE_DOC_TYPES)}")
    with transaction.atomic():
        document = Document.objects.get(pk=document_id)
        status = DocStatus(document.status)
        if status not in REREAD_FROM:
            raise RereadRefused(f"a {status.value} document cannot be read again")
        if doc_type is not None:
            Choice.objects.create(
                document=document,
                extraction_version=latest_version(document),
                kind=ChoiceKind.DOC_TYPE.value,
                target=DOC_TARGET,
                value=doc_type.value,
                actor=actor,
            )
        if status is DocStatus.NOT_TARGET and chosen_doc_type(document) is None:
            raise RereadRefused(
                "choose the document kind before reading a not_target document again"
            )
        job = Job.objects.create(
            document=document,
            status=JobStatus.QUEUED.value,
            attempt=Job.objects.filter(document=document).count() + 1,
        )
        event = _move(document, actor, EventType.REREAD, DocStatus.QUEUED)
        if reason is not None and reason.strip():
            EventText.objects.create(event=event, text=reason)
    return job


# --- the worker lock -----------------------------------------------------------------


class WorkerLockHeld(RuntimeError):
    pass


class WorkerLock:
    """An exclusive ``flock`` on the data folder's lock file, held until ``release``.

    The operating system drops it when the process ends, also when it is killed.
    """

    def __init__(self, path: Path, fd: int) -> None:
        self.path = path
        self._fd: int | None = fd

    @property
    def held(self) -> bool:
        return self._fd is not None

    def release(self) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def acquire_worker_lock() -> WorkerLock:
    """Take the worker lock in the data folder of the database (``settings.DATA_DIR``)
    without waiting. Raises ``WorkerLockHeld``."""
    base = data_dir()
    base.mkdir(parents=True, exist_ok=True)
    path = base / LOCK_FILE
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        os.close(fd)
        raise WorkerLockHeld(f"another worker holds {LOCK_FILE}") from error
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return WorkerLock(path, fd)


@contextmanager
def worker_lock() -> Iterator[WorkerLock]:
    lock = acquire_worker_lock()
    try:
        yield lock
    finally:
        lock.release()


def _require(lock: WorkerLock) -> None:
    if not lock.held:
        raise RuntimeError("the worker lock is not held")


def _response_rel(job_id: int) -> str:
    return f"{RESPONSES_DIR}/job-{job_id}.raw"


def recover_interrupted(lock: WorkerLock) -> list[int]:
    """Turn every running job into an ``interrupted`` failure and its reading
    document into read_failed. Only the holder of the worker lock may do this."""
    _require(lock)
    recovered: list[int] = []
    with transaction.atomic():
        for job in Job.objects.select_related("document").filter(status=JobStatus.RUNNING.value):
            raw_rel = _response_rel(job.pk)
            job.status = JobStatus.FAILED.value
            job.failure_kind = FailureKind.INTERRUPTED.value
            job.failure_detail = INTERRUPTED_DETAIL
            if job.raw_response_path is None and (data_dir() / raw_rel).is_file():
                job.raw_response_path = raw_rel
            job.finished_at = timezone.now()
            job.save()
            if job.document.status == DocStatus.READING.value:
                _move(job.document, WORKER_ACTOR, EventType.READ_FAILED, DocStatus.READ_FAILED)
            recovered.append(job.pk)
    return recovered


# --- running one job -----------------------------------------------------------------


@dataclass(frozen=True)
class ClaimedJob:
    job_id: int
    document_id: int
    page_paths: tuple[str, ...]
    page_hashes: tuple[str, ...]
    doc_type_hint: DocType | None


@dataclass(frozen=True)
class JobResult:
    job_id: int
    document_id: int
    status: JobStatus
    failure_kind: FailureKind | None


class JobStateError(RuntimeError):
    """The job or its document is not in the state the worker left it in."""


def claim_next(lock: WorkerLock, config: AppConfig) -> ClaimedJob | None:
    """Move the oldest queued job to running and its document to reading, in one
    short transaction. Returns ``None`` when no job is queued."""
    _require(lock)
    with transaction.atomic():
        job = (
            Job.objects.select_related("document")
            .filter(status=JobStatus.QUEUED.value)
            .order_by("id")
            .first()
        )
        if job is None:
            return None
        document = job.document
        if document.status != DocStatus.QUEUED.value:
            raise JobStateError(f"job {job.pk}: document is {document.status}, not queued")
        hint = chosen_doc_type(document)
        job.status = JobStatus.RUNNING.value
        job.config_id = config.config_id
        job.doc_type_hint = None if hint is None else hint.value
        job.started_at = timezone.now()
        job.save()
        _move(document, WORKER_ACTOR, EventType.READ_STARTED, DocStatus.READING)
        pages = list(Page.objects.filter(document=document).order_by("no"))
    return ClaimedJob(
        job_id=job.pk,
        document_id=document.pk,
        page_paths=tuple(p.image_path for p in pages),
        page_hashes=tuple(p.sha256 for p in pages),
        doc_type_hint=hint,
    )


def _read_pages(claimed: ClaimedJob) -> list[bytes]:
    pages: list[bytes] = []
    for rel, expected_hash in zip(claimed.page_paths, claimed.page_hashes, strict=True):
        data = (data_dir() / rel).read_bytes()
        if sha256_hex(data) != expected_hash:
            raise OSError(f"page file {rel} changed after upload")
        pages.append(data)
    return pages


COST_CAP_DETAIL = "cost cap"
COST_LEDGER_DETAIL = "cost ledger"
COST_WARNINGS_SHOWN: set[str] = set()
"""Ledger paths whose 80 % notice this process has printed (one line per run)."""
LEDGER_WRITE_FAILURES: list[str] = []
"""Ledger lines this process could not write. Once one is here, ``cost_gate``
refuses every further billable call of the process."""


def _provider_of(config: AppConfig) -> ProviderMeta | None:
    external = config.external
    if external is None:
        return None
    return ProviderMeta(external.provider_host, external.model_id, None)


def _cost_notice(ledger: cost.CostLedger, total: Fraction) -> None:
    """One line on standard error, once per ledger and process, when the total is
    over ``WARN_SHARE`` of the cap."""
    key = str(ledger.path)
    if total > cost.COST_CAP_USD * cost.WARN_SHARE and key not in COST_WARNINGS_SHOWN:
        COST_WARNINGS_SHOWN.add(key)
        share = cost.WARN_SHARE * 100
        print(
            f"mda: cost notice: the external cost ledger total is {cost.usd_text(total)} USD,"
            f" over {share} % of the {cost.usd_text(cost.COST_CAP_USD)} USD cap",
            file=sys.stderr,
        )


def cost_gate(config: AppConfig) -> tuple[cost.CostLedger | None, Failure | None]:
    """Before calling a billable extractor: the ledger to charge, or the failure
    to record instead of calling (no ledger, a ledger that cannot be read, or a
    total at or above the cap). A configuration that is not billable passes."""
    if not config.billable:
        return None, None
    meta = _provider_of(config)
    if LEDGER_WRITE_FAILURES:
        detail = (
            f"{COST_LEDGER_DETAIL}: an earlier cost of this process could not be recorded"
            f" ({len(LEDGER_WRITE_FAILURES)} line(s) on standard error); the provider was"
            " not called"
        )
        return None, Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
    try:
        ledger = cost.CostLedger.from_env()
        total = ledger.total()
    except cost.LedgerError as error:
        detail = f"{COST_LEDGER_DETAIL}: {error}; the provider was not called"
        return None, Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
    _cost_notice(ledger, total)
    if total >= cost.COST_CAP_USD:
        detail = (
            f"{COST_CAP_DETAIL}: the cost ledger total {cost.usd_text(total)} USD is at or over"
            f" the {cost.usd_text(cost.COST_CAP_USD)} USD cap; the provider was not called"
        )
        return None, Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
    return ledger, None


def charge(ledger: cost.CostLedger, config: AppConfig, outcome: ExtractOutcome) -> ExtractOutcome:
    """After calling a billable extractor: append one ledger line when the outcome
    reports billed tokens, success or failure. A line that cannot be written turns
    the outcome into a ``provider_error`` failure (the raw response, usage and
    metadata are kept), so a call is never kept without its cost on record."""
    usage = outcome.usage
    external = config.external
    if external is None or not cost.billed_tokens(usage) or usage is None:
        return outcome
    usd = cost.usd_for(external.model_id, usage)
    meta = outcome.provider_meta
    request_id = None if meta is None or meta.request_id is None else storable(meta.request_id)
    entry: dict[str, JsonValue] = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "mda",
        "config_id": config.config_id,
        "provider_host": external.provider_host if meta is None else storable(meta.provider_host),
        "model_id": external.model_id if meta is None else storable(meta.model_id),
        "request_id": request_id,
        **{key: usage.get(key, 0) for key in cost.BILLED_KEYS},
        "usd": cost.usd_text(usd),
    }
    try:
        total = ledger.append(entry)
    except cost.LedgerTotalUnknown:
        # The line is on record; the next cost_gate refuses the unreadable ledger.
        return outcome
    except cost.LedgerError as error:
        line = cost.ledger_line(entry)
        LEDGER_WRITE_FAILURES.append(line)
        if isinstance(error, cost.LedgerWriteUncertain):
            # The line may be in the ledger already: adding it blindly could count
            # the call twice.
            advice = (
                f"this line may already be in the ledger ({error}); look for its ts"
                f" {entry['ts']} and request_id {entry['request_id']} there and add it by"
                f" hand only if it is missing: {line}"
            )
        else:
            advice = f"this line could not be written ({error}); add it by hand: {line}"
        print(f"mda: cost ledger: {advice}", file=sys.stderr)
        detail = (
            f"{COST_LEDGER_DETAIL}: the cost of this call ({cost.usd_text(usd)} USD) could not"
            f" be recorded: {error}"
        )
        return Failure(
            FailureKind.PROVIDER_ERROR,
            detail,
            outcome.raw_response or None,
            usage,
            outcome.provider_meta,
        )
    _cost_notice(ledger, total)
    return outcome


def _spent(extractor: Extractor) -> dict[str, int] | None:
    """The tokens an external extractor has reported in its current ``extract``."""
    if isinstance(extractor, ExternalExtractor):
        return dict(extractor.spent) or None
    return None


def _call(extractor: Extractor, claimed: ClaimedJob, config: AppConfig) -> ExtractOutcome:
    if connection.in_atomic_block:
        raise RuntimeError("an extractor must not be called inside a database transaction")
    try:
        pages = _read_pages(claimed)
    except OSError as error:
        return Failure(FailureKind.INTERRUPTED, f"page images unavailable: {error}", None)
    ledger, refused = cost_gate(config)
    if refused is not None:
        return refused
    try:
        returned: object = extractor.extract(pages, config.options(claimed.doc_type_hint))
    except Exception as error:
        outcome: ExtractOutcome = Failure(
            FailureKind.PROVIDER_ERROR,
            f"the extractor raised {type(error).__name__}: {error}",
            None,
            _spent(extractor),
            _provider_of(config),
        )
    except BaseException:
        # Interrupted (Ctrl-C) during the call: what the provider reported so far
        # still goes on the ledger before the interruption goes on.
        if ledger is not None:
            stopped = Failure(
                FailureKind.INTERRUPTED,
                "interrupted during the call",
                None,
                _spent(extractor),
                _provider_of(config),
            )
            charge(ledger, config, stopped)
        raise
    else:
        outcome = checked_outcome(returned)
    if ledger is not None:
        outcome = charge(ledger, config, outcome)
    return outcome


def _usage_ok(usage: object) -> bool:
    return usage is None or (
        isinstance(usage, dict)
        and all(
            isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
            for k, v in usage.items()
        )
    )


def _meta_ok(meta: object) -> bool:
    if meta is None:
        return True
    if not isinstance(meta, ProviderMeta):
        return False
    request: object = meta.request_id
    host: object = meta.provider_host
    model: object = meta.model_id
    return isinstance(host, str) and isinstance(model, str) and isinstance(request, str | None)


def checked_outcome(returned: object) -> ExtractOutcome:
    """What an extractor returned, with every field's type checked. A value that is
    not an outcome, or an outcome with a field of the wrong type, becomes a
    ``provider_error`` failure; a success without a raw response becomes an
    ``interrupted`` failure (its result is not saved). The raw response, usage and
    metadata are kept wherever their types are right."""
    if not isinstance(returned, Success | Failure):
        return Failure(
            FailureKind.PROVIDER_ERROR,
            f"the extractor returned {type(returned).__name__}, not an outcome",
            None,
        )
    raw: object = returned.raw_response
    usage: object = returned.usage
    meta: object = returned.provider_meta
    problems: list[str] = []
    if isinstance(returned, Failure):
        kind: object = returned.kind
        detail: object = returned.detail
        if not isinstance(kind, FailureKind):
            problems.append(f"kind {kind!r}")
        if not isinstance(detail, str):
            problems.append("detail")
        if raw is not None and not isinstance(raw, bytes):
            problems.append("raw_response")
    elif not isinstance(raw, bytes):
        problems.append("raw_response")
    if not _usage_ok(usage):
        problems.append("usage")
    if not _meta_ok(meta):
        problems.append("provider_meta")
    good_raw = raw if isinstance(raw, bytes) and raw else None
    good_usage = returned.usage if _usage_ok(usage) else None
    good_meta = returned.provider_meta if _meta_ok(meta) else None
    if problems:
        return Failure(
            FailureKind.PROVIDER_ERROR,
            f"the extractor returned an outcome with bad fields: {', '.join(problems)}",
            good_raw,
            good_usage,
            good_meta,
        )
    if isinstance(returned, Success) and good_raw is None:
        return Failure(
            FailureKind.INTERRUPTED,
            "the extractor reported success without a raw response; the result was not saved",
            None,
            good_usage,
            good_meta,
        )
    return returned


def _checked_result(outcome: Success, page_count: int) -> ExtractionResult | str:
    """The success's result validated again (shape and semantic checks), or the
    problem as text. Any exception while checking is a problem too."""
    given: object = outcome.result
    if not isinstance(given, ExtractionResult):
        return f"result is a {type(given).__name__}, not an ExtractionResult"
    try:
        # warnings="error": a value of the wrong type (a result made without
        # validation) is an error here, not quietly written as null.
        result = ExtractionResult.model_validate_json(given.model_dump_json(warnings="error"))
        found = semantic_errors(result, page_count)
    except Exception as error:
        return f"result does not validate: {type(error).__name__}: {error}"
    if found:
        return "semantic check: " + "; ".join(str(e) for e in found[:5])
    return result


def _locked_rows(claimed: ClaimedJob) -> tuple[Job, Document]:
    job = Job.objects.get(pk=claimed.job_id)
    document = Document.objects.get(pk=claimed.document_id)
    if job.status != JobStatus.RUNNING.value or document.status != DocStatus.READING.value:
        raise JobStateError(
            f"job {job.pk} is {job.status} and its document {document.status}; nothing written"
        )
    return job, document


def storable(text: str) -> str:
    """``text`` with every lone surrogate (a code point UTF-8 cannot hold, which
    decoding escaped JSON can produce) replaced by U+FFFD. Text written to the
    database or a file from a provider goes through this."""
    if not any(_SURROGATES[0] <= ord(c) <= _SURROGATES[1] for c in text):
        return text
    return "".join("\ufffd" if _SURROGATES[0] <= ord(c) <= _SURROGATES[1] else c for c in text)


def _fill_provider(job: Job, outcome: Success | Failure) -> None:
    meta = outcome.provider_meta
    if meta is not None:
        job.provider_host = storable(meta.provider_host)
        job.model_id = storable(meta.model_id)
        job.request_id = None if meta.request_id is None else storable(meta.request_id)
    if outcome.usage is not None:
        job.usage = {storable(key): value for key, value in outcome.usage.items()}


def _record_failure(claimed: ClaimedJob, failure: Failure, raw_rel: str | None) -> JobResult:
    detail = failure.detail
    if raw_rel is None and failure.raw_response is not None:
        try:
            write_atomic(data_dir() / _response_rel(claimed.job_id), failure.raw_response)
            raw_rel = _response_rel(claimed.job_id)
        except (OSError, TypeError, ValueError) as error:
            detail = f"{detail} (raw response not stored: {error})"

    def write_rows() -> None:
        with transaction.atomic():
            job, document = _locked_rows(claimed)
            job.status = JobStatus.FAILED.value
            job.failure_kind = failure.kind.value
            job.failure_detail = storable(detail)
            job.raw_response_path = raw_rel
            job.finished_at = timezone.now()
            _fill_provider(job, failure)
            job.save()
            _move(document, WORKER_ACTOR, EventType.READ_FAILED, DocStatus.READ_FAILED)

    _with_retries(write_rows)
    return JobResult(claimed.job_id, claimed.document_id, JobStatus.FAILED, failure.kind)


def _record_success(claimed: ClaimedJob, outcome: Success, result: ExtractionResult) -> JobResult:
    raw_rel = _response_rel(claimed.job_id)
    try:
        write_atomic(data_dir() / raw_rel, outcome.raw_response)
    except (OSError, TypeError, ValueError) as error:
        failure = Failure(
            FailureKind.INTERRUPTED,
            f"the raw response could not be stored, so the result was not saved: {error}",
            None,
            outcome.usage,
            outcome.provider_meta,
        )
        return _record_failure(claimed, failure, None)

    def write_rows() -> None:
        with transaction.atomic():
            job, document = _locked_rows(claimed)
            Extraction.objects.create(
                document=document,
                version=latest_version(document) + 1,
                job=job,
                config_id=job.config_id,
                result_json=result.model_dump_json(),
                raw_response_path=raw_rel,
            )
            job.status = JobStatus.SUCCEEDED.value
            job.raw_response_path = raw_rel
            job.finished_at = timezone.now()
            _fill_provider(job, outcome)
            job.save()
            chosen = chosen_doc_type(document)
            kind = result.doc_type if chosen is None else chosen
            after = DocStatus.NOT_TARGET if kind is DocType.OTHER else DocStatus.REVIEW
            _move(document, WORKER_ACTOR, EventType.READ_SUCCEEDED, after)

    try:
        _with_retries(write_rows)
    except JobStateError:
        raise
    except Exception as error:
        failure = Failure(
            FailureKind.INTERRUPTED,
            f"the result could not be saved: {type(error).__name__}: {error}",
            outcome.raw_response,
            outcome.usage,
            outcome.provider_meta,
        )
        return _record_failure(claimed, failure, raw_rel)
    return JobResult(claimed.job_id, claimed.document_id, JobStatus.SUCCEEDED, None)


def run_claimed(claimed: ClaimedJob, extractor: Extractor, config: AppConfig) -> JobResult:
    """Call the extractor for a claimed job and store the outcome."""
    outcome = _call(extractor, claimed, config)
    match outcome:
        case Success():
            checked = _checked_result(outcome, len(claimed.page_paths))
            if isinstance(checked, str):
                failure = Failure(
                    FailureKind.MALFORMED,
                    checked,
                    outcome.raw_response,
                    outcome.usage,
                    outcome.provider_meta,
                )
                return _record_failure(claimed, failure, None)
            return _record_success(claimed, outcome, checked)
        case Failure():
            return _record_failure(claimed, outcome, None)
        case _:
            assert_never(outcome)


def run_pending(lock: WorkerLock, extractor: Extractor, config: AppConfig) -> list[JobResult]:
    """Run queued jobs one at a time until none is left."""
    results: list[JobResult] = []
    while (claimed := claim_next(lock, config)) is not None:
        results.append(run_claimed(claimed, extractor, config))
    return results


def run_worker(
    extractor: Extractor,
    config: AppConfig,
    *,
    once: bool,
    poll_seconds: float = 2.0,
) -> list[JobResult]:
    """Take the lock (or raise ``WorkerLockHeld``), recover interrupted jobs, then
    run queued jobs. With ``once`` it returns when no job is queued; otherwise it
    keeps polling."""
    results: list[JobResult] = []
    with worker_lock() as lock:
        recover_interrupted(lock)
        while True:
            results.extend(run_pending(lock, extractor, config))
            if once:
                return results
            time.sleep(poll_seconds)
