"""Read jobs in one process (plan 5.9; T-JOB 2, 3, 5, 6, 7).

The worker's process-level behaviour (the lock file, a killed worker) is in
``tests/test_worker_process.py``; G5 and ``extract-batch`` are in
``tests/test_extract_batch.py``.
"""

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from django.db import connection, transaction
from mdcontract.enums import ChoiceKind, DocStatus, DocType, FailureKind, Route
from mdcontract.extraction import ExtractionResult
from pydantic import JsonValue

from mda.config import AppConfig, parse_config
from mda.extract import ExtractOptions, Extractor, ExtractOutcome, Failure, Success
from mda.extract.fake import FAKE_HOST, FakeExtractor, FakeOutcome
from mda.extract.finish import parse_model_output
from mda.extract.replay import (
    NO_STORED_RESPONSE,
    RecordedOutcome,
    ReplayExtractor,
    make_record,
    write_record,
)
from mda.jobs import (
    JobResult,
    RereadRefused,
    acquire_worker_lock,
    claim_next,
    current_inputs,
    recover_interrupted,
    reread,
    run_claimed,
    run_pending,
    upload,
    worker_lock,
)
from mda.master import load_master
from mda.models import (
    Choice,
    ConfirmedQty,
    Document,
    Event,
    Extraction,
    FieldEdit,
    Job,
    Page,
)
from mda.pages import UploadFile
from mda.review_inputs import review_view
from tests.ledger_builders import initial
from tests.reconcile_builders import world
from tests.samples import A4, A4_LANDSCAPE, jpeg, make_pdf, png
from tests.test_extract_finish import example_text

FAKE = parse_config({"extractor": "fake"})


def run_jobs(extractor: Extractor, config: AppConfig = FAKE) -> list[JobResult]:
    with worker_lock() as lock:
        return run_pending(lock, extractor, config)


def new_document(shade: int = 0, pages: int = 1) -> Document:
    files = [UploadFile(f"p{n}.png", png((400, 560), shade * 10 + n)) for n in range(1, pages + 1)]
    return upload(files, actor="tester")


def stored_pages(document: Document, data: Path) -> list[bytes]:
    return [
        (data / p.image_path).read_bytes()
        for p in Page.objects.filter(document=document).order_by("no")
    ]


def fresh(document: Document) -> Document:
    return Document.objects.get(pk=document.pk)


def transitions(document: Document) -> list[tuple[str, str | None, str, str]]:
    return [
        (e.type, e.from_status, e.to_status, e.actor)
        for e in Event.objects.filter(document=document).order_by("id")
    ]


# --- success -------------------------------------------------------------------------


def test_successful_read(app_db: Path) -> None:
    document = new_document()
    fake = FakeExtractor()
    [result] = run_jobs(fake)
    assert result.status.value == "succeeded"
    document = fresh(document)
    assert document.status == DocStatus.REVIEW.value
    extraction = Extraction.objects.get(document=document)
    assert extraction.version == 1
    assert extraction.config_id == FAKE.config_id
    stored = ExtractionResult.model_validate_json(extraction.result_json)
    assert stored.doc_type is DocType.DELIVERY_NOTE
    job = Job.objects.get(document=document)
    assert (job.status, job.failure_kind, job.config_id) == ("succeeded", None, FAKE.config_id)
    assert (job.provider_host, job.model_id, job.request_id) == (FAKE_HOST, "fake", "fake-1")
    assert job.usage == {"input_tokens": 0, "output_tokens": 0}
    assert job.raw_response_path == extraction.raw_response_path
    raw = (app_db / extraction.raw_response_path).read_bytes()
    assert ExtractionResult.model_validate(parse_model_output(raw.decode(), 1)) == stored
    assert transitions(document) == [
        ("uploaded", None, "queued", "tester"),
        ("read_started", "queued", "reading", "worker"),
        ("read_succeeded", "reading", "review", "worker"),
    ]
    assert document.row_version == 2


def test_other_document_becomes_not_target(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor(FakeOutcome.OTHER))
    assert fresh(document).status == DocStatus.NOT_TARGET.value
    assert Extraction.objects.filter(document=document).count() == 1


# --- T-JOB 2: each failure kind leaves a failed job and no extraction ---------------------


@pytest.mark.parametrize(
    ("outcome", "kind", "has_raw"),
    [
        (FakeOutcome.TIMEOUT, FailureKind.TIMEOUT, False),
        (FakeOutcome.MALFORMED, FailureKind.MALFORMED, True),
        (FakeOutcome.SEMANTIC, FailureKind.MALFORMED, True),
        (FakeOutcome.REFUSAL, FailureKind.REFUSAL, True),
        (FakeOutcome.TRUNCATED, FailureKind.TRUNCATED, True),
        (FakeOutcome.PROVIDER_ERROR, FailureKind.PROVIDER_ERROR, False),
    ],
)
def test_t_job_2_failure_kinds(
    app_db: Path, outcome: FakeOutcome, kind: FailureKind, has_raw: bool
) -> None:
    document = new_document()
    [result] = run_jobs(FakeExtractor(outcome))
    assert result.failure_kind is kind
    job = Job.objects.get(document=document)
    assert (job.status, job.failure_kind) == ("failed", kind.value)
    assert job.failure_detail
    assert Extraction.objects.count() == 0
    document = fresh(document)
    assert document.status == DocStatus.READ_FAILED.value
    assert transitions(document)[-1] == ("read_failed", "reading", "read_failed", "worker")
    # A response the provider sent is stored, not dropped.
    assert (job.raw_response_path is not None) is has_raw
    if job.raw_response_path is not None:
        assert (app_db / job.raw_response_path).is_file()
    assert job.provider_host == FAKE_HOST


def test_t_job_2_semantic_failure_detail(app_db: Path) -> None:
    new_document()
    run_jobs(FakeExtractor(FakeOutcome.SEMANTIC))
    detail = Job.objects.get().failure_detail
    assert detail.startswith("semantic check: read_without_value at header.doc_number")


class RaisingExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        raise ConnectionError("network down")


def test_extractor_exception_is_a_failed_job(app_db: Path) -> None:
    document = new_document()
    [result] = run_jobs(RaisingExtractor())
    assert result.failure_kind is FailureKind.PROVIDER_ERROR
    job = Job.objects.get()
    assert "ConnectionError: network down" in job.failure_detail
    assert fresh(document).status == DocStatus.READ_FAILED.value
    assert Extraction.objects.count() == 0


class BadSuccessExtractor:
    """Returns a ``Success`` whose result names a page the document does not have."""

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        result = parse_model_output(example_text(), 2)
        return Success(result, b"raw", None, None)


def test_success_with_a_result_for_other_pages_is_malformed(app_db: Path) -> None:
    document = new_document(pages=1)
    [result] = run_jobs(BadSuccessExtractor())
    assert result.failure_kind is FailureKind.MALFORMED
    job = Job.objects.get()
    assert "page_out_of_range" in job.failure_detail
    assert job.raw_response_path is not None
    assert fresh(document).status == DocStatus.READ_FAILED.value
    assert Extraction.objects.count() == 0


# --- T-JOB 6: what reaches the extractor --------------------------------------------------


def test_t_job_6_extractor_receives_page_bytes_and_options_only(app_db: Path) -> None:
    uploads = {
        "png": [UploadFile("b.png", png((700, 990), 2)), UploadFile("a.png", png((700, 990), 1))],
        "jpeg": [UploadFile("only.jpg", jpeg((600, 900), 3))],
        "pdf": [UploadFile("doc.pdf", make_pdf([A4, A4_LANDSCAPE]))],
        "big": [UploadFile("big.png", png((2000, 3000), 4))],
    }
    documents = {name: upload(files, actor="tester") for name, files in uploads.items()}
    fake = FakeExtractor()
    run_jobs(fake, parse_config({"extractor": "fake", "max_long_edge": 1624}))
    assert len(fake.received) == len(documents)
    for call, (name, document) in zip(fake.received, documents.items(), strict=True):
        assert type(call.pages) is list
        assert all(type(page) is bytes for page in call.pages)
        assert call.pages == stored_pages(document, app_db), name
        assert type(call.opts) is ExtractOptions
        assert call.opts == ExtractOptions(doc_type_hint=None, max_long_edge=1624)
    # Images that fit the box reach the extractor exactly as uploaded.
    assert fake.received[0].pages == [uploads["png"][1].data, uploads["png"][0].data]
    assert fake.received[1].pages == [uploads["jpeg"][0].data]
    assert fake.received[3].pages != [uploads["big"][0].data]
    # Nothing can be attached to the fake on the side.
    name = "document_id"
    with pytest.raises(AttributeError):
        setattr(fake, name, 1)


def test_t_job_6_hint_is_the_chosen_document_kind(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor(FakeOutcome.OTHER))
    assert fresh(document).status == DocStatus.NOT_TARGET.value
    reread(document.pk, actor="tester", doc_type=DocType.PURCHASE_ORDER)
    fake = FakeExtractor()
    run_jobs(fake)
    [call] = fake.received
    assert call.opts == ExtractOptions(doc_type_hint=DocType.PURCHASE_ORDER, max_long_edge=2296)
    assert Job.objects.filter(document=document).order_by("-id")[0].doc_type_hint == (
        "purchase_order"
    )
    assert fresh(document).status == DocStatus.REVIEW.value


def test_the_chosen_kind_counts_when_the_extractor_says_other(app_db: Path) -> None:
    """K20: after the choice the status and the route are the chosen kind's, though the read
    calls the document ``other`` again."""
    load_master(world(), initial())
    document = new_document()
    extractor = FakeExtractor(FakeOutcome.OTHER)
    run_jobs(extractor)
    reread(document.pk, actor="tester", doc_type=DocType.PURCHASE_ORDER)
    run_jobs(extractor)
    newest = Extraction.objects.filter(document=document).latest("version")
    assert newest.version == 2
    assert ExtractionResult.model_validate_json(newest.result_json).doc_type is DocType.OTHER
    assert fresh(document).status == DocStatus.REVIEW.value
    reconciled = review_view(document.pk).reconcile
    assert reconciled is not None
    assert reconciled.route is Route.OUTBOUND


class LockProbeExtractor:
    """Inside ``extract``, checks from a second connection that the claim is
    committed and that the database can be written (no lock is held)."""

    def __init__(self, db_file: Path) -> None:
        self.db_file = db_file
        self.seen: list[tuple[str, str]] = []

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        assert not connection.in_atomic_block
        other = sqlite3.connect(self.db_file, timeout=0, isolation_level=None)
        try:
            row = other.execute(
                "SELECT j.status, d.status FROM mda_job j JOIN mda_document d"
                " ON d.id = j.document_id"
            ).fetchone()
            self.seen.append((row[0], row[1]))
            other.execute("BEGIN IMMEDIATE")
            other.execute("CREATE TABLE probe_write (v INTEGER)")
            other.execute("ROLLBACK")
        finally:
            other.close()
        return FakeExtractor().extract(pages, opts)


def test_no_database_lock_is_held_while_the_extractor_runs(app_db: Path) -> None:
    new_document()
    probe = LockProbeExtractor(app_db / "mda.sqlite3")
    [result] = run_jobs(probe)
    assert probe.seen == [("running", "reading")]
    assert result.status.value == "succeeded"


def test_extractor_is_never_called_inside_a_transaction(app_db: Path) -> None:
    new_document()
    fake = FakeExtractor()
    lock = acquire_worker_lock()
    try:
        claimed = claim_next(lock, FAKE)
        assert claimed is not None
        with (
            pytest.raises(RuntimeError, match="inside a database transaction"),
            transaction.atomic(),
        ):
            run_claimed(claimed, fake, FAKE)
    finally:
        lock.release()
    assert fake.received == []


# --- T-JOB 3: re-reading makes a new version ------------------------------------------


def test_t_job_3_reread_makes_a_new_version(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor())
    first = Extraction.objects.get(document=document)
    FieldEdit.objects.create(
        document=document, extraction_version=1, path="header.doc_number", value="X", actor="t"
    )
    Choice.objects.create(
        document=document,
        extraction_version=1,
        kind=ChoiceKind.ITEM.value,
        target="p1-1",
        value="ITEM-1",
        actor="t",
    )
    Choice.objects.create(
        document=document,
        extraction_version=1,
        kind=ChoiceKind.DOC_TYPE.value,
        target="doc",
        value="purchase_order",
        actor="t",
    )
    ConfirmedQty.objects.create(
        document=document, extraction_version=1, line_id="p1-1", qty="40", actor="t"
    )
    before = current_inputs(fresh(document))
    assert (
        before.version,
        len(before.field_edits),
        len(before.choices),
        len(before.confirmed),
    ) == (
        1,
        1,
        2,
        1,
    )
    version_before = fresh(document).row_version

    reread(document.pk, actor="tester", reason="the scan was crooked")
    assert fresh(document).status == DocStatus.QUEUED.value
    fake = FakeExtractor()
    run_jobs(fake)
    document = fresh(document)
    assert document.status == DocStatus.REVIEW.value
    versions = list(
        Extraction.objects.filter(document=document)
        .order_by("version")
        .values_list("version", flat=True)
    )
    assert versions == [1, 2]
    assert Extraction.objects.get(pk=first.pk).result_json == first.result_json
    after = current_inputs(document)
    assert after.version == 2
    assert after.extraction is not None
    assert after.extraction.version == 2
    assert after.field_edits == []
    assert after.confirmed == []
    assert [(c.kind, c.value) for c in after.choices] == [("doc_type", "purchase_order")]
    # The carried-over choice goes to the extractor as the hint.
    assert fake.received[0].opts.doc_type_hint is DocType.PURCHASE_ORDER
    assert ExtractionResult.model_validate_json(after.extraction.result_json).doc_type is (
        DocType.PURCHASE_ORDER
    )
    assert document.row_version > version_before
    jobs = list(Job.objects.filter(document=document).order_by("id"))
    assert [(j.attempt, j.status) for j in jobs] == [(1, "succeeded"), (2, "succeeded")]
    reread_event = Event.objects.filter(document=document, type="reread").get()
    assert (reread_event.from_status, reread_event.to_status) == ("review", "queued")
    assert reread_event.text.text == "the scan was crooked"


def test_failed_reread_keeps_the_old_version_only(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor())
    reread(document.pk, actor="tester")
    run_jobs(FakeExtractor(FakeOutcome.TRUNCATED))
    assert fresh(document).status == DocStatus.READ_FAILED.value
    assert list(Extraction.objects.values_list("version", flat=True)) == [1]
    assert current_inputs(fresh(document)).version == 1


def test_reread_from_read_failed(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor(FakeOutcome.TIMEOUT))
    reread(document.pk, actor="tester")
    run_jobs(FakeExtractor())
    assert fresh(document).status == DocStatus.REVIEW.value
    assert Extraction.objects.get(document=document).version == 1


@pytest.mark.parametrize(
    "status", [DocStatus.QUEUED, DocStatus.READING, DocStatus.APPROVED, DocStatus.HELD]
)
def test_reread_refused_from_other_states(app_db: Path, status: DocStatus) -> None:
    document = new_document()
    Job.objects.update(status="failed", failure_kind="timeout")
    Document.objects.filter(pk=document.pk).update(status=status.value)
    jobs = Job.objects.count()
    with pytest.raises(RereadRefused):
        reread(document.pk, actor="tester", doc_type=DocType.DELIVERY_NOTE)
    assert Job.objects.count() == jobs
    assert Choice.objects.count() == 0
    assert fresh(document).status == status.value


def test_reread_of_not_target_needs_a_chosen_kind(app_db: Path) -> None:
    document = new_document()
    run_jobs(FakeExtractor(FakeOutcome.OTHER))
    with pytest.raises(RereadRefused):
        reread(document.pk, actor="tester")
    with pytest.raises(RereadRefused):
        reread(document.pk, actor="tester", doc_type=DocType.OTHER)
    assert Job.objects.count() == 1
    assert fresh(document).status == DocStatus.NOT_TARGET.value
    # A kind chosen earlier (on the not_target document) is enough.
    Choice.objects.create(
        document=document,
        extraction_version=1,
        kind=ChoiceKind.DOC_TYPE.value,
        target="doc",
        value="delivery_note",
        actor="t",
    )
    reread(document.pk, actor="tester")
    assert fresh(document).status == DocStatus.QUEUED.value


# --- T-JOB 5: the database write fails after the raw response file is written -------------


def test_t_job_5_failed_save_after_the_raw_file(app_db: Path) -> None:
    document = new_document()
    job_id = Job.objects.get(document=document).pk
    raw_path = app_db / "responses" / f"job-{job_id}.raw"
    answer = FakeExtractor().extract(stored_pages(document, app_db), ExtractOptions(None, 2296))
    assert isinstance(answer, Success)
    statements: list[str] = []
    raw_at_insert: list[bytes | None] = []

    def recorder(
        execute: Callable[[str, object, bool, dict[str, object]], object],
        sql: str,
        params: object,
        many: bool,
        context: dict[str, object],
    ) -> object:
        statements.append(sql)
        if sql.startswith('INSERT INTO "mda_extraction"'):
            # The raw response file is complete before the extraction row is written.
            raw_at_insert.append(raw_path.read_bytes() if raw_path.is_file() else None)
        return execute(sql, params, many, context)

    with connection.cursor() as cursor:
        # Fails the last write of the success transaction, after the extraction insert.
        cursor.execute(
            "CREATE TRIGGER fail_review BEFORE INSERT ON mda_event"
            " WHEN NEW.to_status = 'review'"
            " BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        )
    with connection.execute_wrapper(recorder):
        [result] = run_jobs(FakeExtractor())
    assert raw_at_insert == [answer.raw_response]
    inserts = [s for s in statements if s.startswith("INSERT INTO")]
    assert any('"mda_extraction"' in s for s in inserts)
    assert result.failure_kind is FailureKind.INTERRUPTED
    assert Extraction.objects.count() == 0
    document = fresh(document)
    assert document.status == DocStatus.READ_FAILED.value
    job = Job.objects.get()
    assert job.status == "failed"
    assert "injected failure" in job.failure_detail
    assert job.raw_response_path == f"responses/job-{job_id}.raw"
    assert raw_path.read_bytes() == answer.raw_response


# --- T-JOB 7: replay ------------------------------------------------------------------


def test_t_job_7_replay_gives_the_stored_response(app_db: Path, tmp_path: Path) -> None:
    store = tmp_path / "replay"
    document = new_document(shade=7, pages=2)
    pages = stored_pages(document, app_db)
    raw_response: JsonValue = {"id": "msg_x", "content": [{"type": "text", "text": "..."}]}
    record = make_record(
        pages,
        RecordedOutcome.SUCCESS,
        example_text(),
        raw_response,
        {"input_tokens": 12556, "output_tokens": 7466},
        None,
    )
    write_record(store, record)
    other = new_document(shade=8)
    config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    run_jobs(ReplayExtractor(store), config)
    extraction = Extraction.objects.get(document=document)
    assert ExtractionResult.model_validate_json(extraction.result_json) == parse_model_output(
        example_text(), 2
    )
    raw = json.loads((app_db / extraction.raw_response_path).read_text(encoding="utf-8"))
    assert raw == raw_response
    job = Job.objects.get(document=document)
    assert job.usage == {"input_tokens": 12556, "output_tokens": 7466}
    assert fresh(document).status == DocStatus.REVIEW.value
    # No stored response for the other document: a provider_error failure.
    other_job = Job.objects.get(document=other)
    assert (other_job.status, other_job.failure_kind) == ("failed", "provider_error")
    assert NO_STORED_RESPONSE in other_job.failure_detail
    assert fresh(other).status == DocStatus.READ_FAILED.value


def test_t_job_7_replay_record_for_other_pages_is_refused(tmp_path: Path) -> None:
    pages = [png(shade=1)]
    record = make_record(pages, RecordedOutcome.SUCCESS, example_text(), {}, None, None)
    tampered = record.model_copy(update={"page_sha256": ["0" * 64]})
    write_record(tmp_path, tampered)
    outcome = ReplayExtractor(tmp_path).extract(pages, ExtractOptions(None, 2296))
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR


def test_replay_with_malformed_stored_text_is_malformed(tmp_path: Path) -> None:
    pages = [png(shade=2)]
    write_record(
        tmp_path, make_record(pages, RecordedOutcome.SUCCESS, "{broken", {"raw": True}, None, None)
    )
    outcome = ReplayExtractor(tmp_path).extract(pages, ExtractOptions(None, 2296))
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.MALFORMED
    assert outcome.raw_response == b'{"raw": true}'


# --- recovery needs the lock ----------------------------------------------------------


def test_recovery_marks_running_jobs_interrupted(app_db: Path) -> None:
    document = new_document()
    lock = acquire_worker_lock()
    try:
        claimed = claim_next(lock, FAKE)
        assert claimed is not None
        (app_db / "responses").mkdir()
        (app_db / "responses" / f"job-{claimed.job_id}.raw").write_bytes(b"kept")
        assert recover_interrupted(lock) == [claimed.job_id]
    finally:
        lock.release()
    job = Job.objects.get()
    assert (job.status, job.failure_kind) == ("failed", "interrupted")
    assert job.raw_response_path == f"responses/job-{claimed.job_id}.raw"
    assert fresh(document).status == DocStatus.READ_FAILED.value
    assert transitions(document)[-1] == ("read_failed", "reading", "read_failed", "worker")
    with pytest.raises(RuntimeError, match="not held"):
        recover_interrupted(lock)
