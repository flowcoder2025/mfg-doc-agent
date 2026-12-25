"""``mda extract-batch``: read every document of a batch folder, write a run folder.

Each document goes through the application's own path: ``mda.jobs.upload`` (the
page images as files ``p1.png`` ...), a queued job, the worker functions, and the
stored state. ``doc-<id>.json`` is built from the document's status after its
read: review or not_target gives its newest extraction, read_failed gives the
failure kind and detail of its newest job. The output folder must be a path that
does not exist; the files are written to a private hidden folder in its parent
and published by renaming that folder to it.

The caller provides an empty database and data folder (``mda.cli`` makes a
temporary one). A document the upload refuses ends the command with an error
before anything is written to the output folder: the batch folder is the bench's
input and every page there is a PNG that fits the box.

Each document also gets ``raw-<doc_id>.json`` (``mda.rawfiles``): the provider's
responses of its newest job, every call in order, with no request, header or key.

With the local extractor ``doc-<id>.json`` also holds how the read went
(``read_stats``); with every other extractor ``extract_stats`` is null.
"""

import contextlib
import errno
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import mdcontract
from mdcontract.enums import DocStatus, FailureKind, OracleMode, RunCommand
from mdcontract.extraction import ExtractionResult
from mdcontract.layout import batch_doc_dir, batch_docs, page_files
from mdcontract.run import (
    RUN_FILE,
    DocOutput,
    ExtractStats,
    Failure,
    PageHash,
    RawResponses,
    RunInfo,
    doc_file_name,
    raw_file_name,
)

from mda.cli import OutputPathError, hold_off_sigterm, output_problem, output_target
from mda.config import REPO_ROOT, AppConfig, ExtractorKind
from mda.extract import Extractor
from mda.jobs import data_dir, run_pending, upload, worker_lock
from mda.models import Document, Extraction, Job, JobStatus, Page
from mda.pages import UploadFile, UploadRejected
from mda.rawfiles import raw_responses, raw_text

BATCH_ACTOR = "extract-batch"
UNKNOWN_COMMIT = "unknown"
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


class BatchError(RuntimeError):
    pass


DIRTY_SUFFIX = "-dirty"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def app_commit(repo: Path = REPO_ROOT) -> str:
    """``git rev-parse HEAD`` of the application's folder, with ``-dirty`` after it
    when the work tree has uncommitted changes (changed or untracked files that git
    does not ignore, whatever ``status.showUntrackedFiles`` says, or a status git
    cannot give). ``unknown`` outside git."""
    done = _git(repo, "rev-parse", "HEAD")
    if done is None:
        return UNKNOWN_COMMIT
    commit = done.stdout.strip()
    if done.returncode != 0 or _COMMIT_RE.match(commit) is None:
        return UNKNOWN_COMMIT
    status = _git(repo, "status", "--porcelain", "--untracked-files=normal")
    if status is None or status.returncode != 0 or status.stdout.strip():
        return commit + DIRTY_SUFFIX
    return commit


@dataclass(frozen=True)
class BatchDoc:
    ident: str
    pages: list[bytes]


def read_batch(batch_dir: Path) -> list[BatchDoc]:
    """The documents of a batch folder (``mdcontract.layout``), in id order."""
    try:
        return [
            BatchDoc(ident, [p.read_bytes() for p in page_files(batch_doc_dir(batch_dir, ident))])
            for ident in batch_docs(batch_dir)
        ]
    except (OSError, ValueError) as error:
        raise BatchError(f"batch folder: {error}") from error


def doc_output(ident: str, document: Document) -> DocOutput:
    status = DocStatus(document.status)
    if status in (DocStatus.REVIEW, DocStatus.NOT_TARGET):
        extraction = Extraction.objects.filter(document=document).order_by("-version").first()
        if extraction is None:
            raise BatchError(f"{ident}: status {status.value} without an extraction")
        result = ExtractionResult.model_validate_json(extraction.result_json)
        return DocOutput(doc=ident, extraction=result, failure=None)
    if status is DocStatus.READ_FAILED:
        job = Job.objects.filter(document=document).order_by("-id").first()
        if job is None or job.status != JobStatus.FAILED.value or job.failure_kind is None:
            raise BatchError(f"{ident}: read_failed without a failed job")
        failure = Failure(kind=FailureKind(job.failure_kind), detail=job.failure_detail)
        return DocOutput(doc=ident, extraction=None, failure=failure)
    raise BatchError(f"{ident}: status {status.value} after the batch ran")


def doc_raw_responses(ident: str, document: Document) -> RawResponses:
    """``raw-<doc_id>.json`` for the document's newest job."""
    job = Job.objects.filter(document=document).order_by("-id").first()
    if job is None:
        raise BatchError(f"{ident}: no read job")
    try:
        return raw_responses(ident, job, data_dir())
    except (OSError, ValueError) as error:
        raise BatchError(f"{ident}: raw response file: {error}") from error


# How mda.jobs marks a failed read whose raw response could not be written.
RESPONSE_NOT_STORED = "(raw response not stored: "


def _response_lost(job: Job) -> bool:
    """The job made calls (it has their tokens, or says so) but has no raw response."""
    if job.raw_response_path is not None:
        return False
    return job.usage is not None or RESPONSE_NOT_STORED in (job.failure_detail or "")


def read_stats(ident: str, document: Document, config: AppConfig) -> ExtractStats | None:
    """How the document's newest read went, for the local extractor only (``None`` for
    every other one): the attempts of its raw response, and the wall time of its job,
    model loading and re-asks included. A read that made no attempt (the limit passed
    while the model was loading) has 0 calls. ``None`` too when the number of calls is
    not known: a read cut off by a fault of this machine (``interrupted``: a page file
    or the storing of the response or the result), or one whose response was not kept."""
    if config.extractor is not ExtractorKind.LOCAL:
        return None
    job = Job.objects.filter(document=document).order_by("-id").first()
    if job is None or job.started_at is None or job.finished_at is None:
        raise BatchError(f"{ident}: no finished read job")
    if job.failure_kind == FailureKind.INTERRUPTED.value or _response_lost(job):
        return None
    attempts = doc_raw_responses(ident, document).attempts
    return ExtractStats(
        first_response_ok=bool(attempts) and attempts[0].outcome == "success",
        calls=len(attempts),
        elapsed_ms=max(0, (job.finished_at - job.started_at) // timedelta(milliseconds=1)),
    )


def _remove_staging(staging: Path) -> str | None:
    """Remove the staging folder, first making sure it can be written to. Returns
    ``None`` when it is gone, or what kept it: the caller reports that with the
    folder's path instead of leaving it behind silently. SIGTERM is held off from here
    on (``mda.cli.hold_off_sigterm``), so it cannot stop the removal half way."""
    hold_off_sigterm()
    with contextlib.suppress(OSError):
        os.chmod(staging, 0o700)
    try:
        shutil.rmtree(staging)
    except FileNotFoundError:
        return None
    except OSError as error:
        return f"the staging folder {staging} was left behind: {error}"
    return None


def publish(
    files: dict[str, str],
    out_dir: str | Path,
    verify: Callable[[Path], object] | None = None,
) -> None:
    """Write ``files`` (name to text) into a new private (0700) hidden folder in the
    parent of ``out_dir``, then rename that folder to ``out_dir`` in one step.

    ``out_dir`` must be a path that does not exist (``mda.cli.output_target`` and
    ``output_problem``): it is checked again just before the rename, and a rename
    that fails (the path appeared meanwhile) publishes nothing. ``verify``, when
    given, is called with the hidden folder once every file is written; if it
    raises, nothing is published (``mda run-case`` reads the folder back with
    ``load_run_dir`` there). The published folder keeps the staging folder's 0700;
    no mode is changed. Raises ``BatchError`` when the result is not published; on
    any exit without publishing, the hidden folder is removed."""
    try:
        target = output_target(out_dir)
    except OutputPathError as error:
        raise BatchError(f"--out: {error}") from error
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.mda-", dir=target.parent))
    try:
        for name, text in files.items():
            (staging / name).write_text(text, encoding="utf-8")
        if verify is not None:
            try:
                verify(staging)
            except Exception as error:
                raise BatchError(
                    f"--out: the result was not published, it does not read back: {error}"
                ) from error
        # Only "nothing there" allows the rename; a lookup that fails (EIO,
        # EACCES and so on) is not taken as absence.
        try:
            os.lstat(target)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(errno.EEXIST, "already exists", str(target))
        os.rename(staging, target)
    except OSError as error:
        left = _remove_staging(staging)
        note = "" if left is None else f"; {left}"
        raise BatchError(
            f"--out: the result was not published ({target.name} already exists"
            f" or cannot be written): {error}{note}"
        ) from error
    except BaseException as error:
        left = _remove_staging(staging)
        if left is not None:
            error.add_note(left)
        raise


def run_extract_batch(
    batch_dir: Path,
    config: AppConfig,
    out_dir: Path,
    extractor: Extractor,
    commit: str,
) -> list[DocOutput]:
    problem = output_problem(out_dir)
    if problem is not None:
        raise BatchError(f"--out: {problem}")
    docs = read_batch(batch_dir)
    documents: dict[str, Document] = {}
    with worker_lock() as lock:
        for doc in docs:
            files = [UploadFile(f"p{n}.png", data) for n, data in enumerate(doc.pages, 1)]
            try:
                documents[doc.ident] = upload(files, actor=BATCH_ACTOR)
            except UploadRejected as error:
                raise BatchError(f"{doc.ident}: upload refused: {error}") from error
        run_pending(lock, extractor, config)
    outputs: list[DocOutput] = []
    raws: list[RawResponses] = []
    hashes: list[PageHash] = []
    for doc in docs:
        document = Document.objects.get(pk=documents[doc.ident].pk)
        stats = read_stats(doc.ident, document, config)
        output = doc_output(doc.ident, document)
        outputs.append(output.model_copy(update={"extract_stats": stats}))
        raws.append(doc_raw_responses(doc.ident, document))
        for page in Page.objects.filter(document=document).order_by("no"):
            hashes.append(PageHash(doc=doc.ident, page=page.no, sha256=page.sha256))
    run = RunInfo(
        command=RunCommand.EXTRACT_BATCH,
        config_id=config.config_id,
        config=config.content,
        app_commit=commit,
        contract_version=mdcontract.__version__,
        level=None,
        case_id=None,
        oracle=OracleMode.NONE,
        pages=hashes,
    )
    contents = {doc_file_name(o.doc): o.model_dump_json(indent=2) + "\n" for o in outputs}
    contents.update({raw_file_name(r.doc): raw_text(r) for r in raws})
    contents[RUN_FILE] = run.model_dump_json(indent=2) + "\n"
    publish(contents, out_dir)
    return outputs
