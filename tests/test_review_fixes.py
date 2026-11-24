"""Tests written for the first review round of WI-007 (fix list items 1 to 15;
item 6 is in ``tests/test_jobs.py::test_t_job_5_failed_save_after_the_raw_file``,
item 16 in ``tests/structure/test_licenses.py``). Each test name starts with its
item number."""

import errno
import hashlib
import inspect
import io
import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from django.db import OperationalError, connection
from django.test import override_settings
from mdcontract.enums import DocStatus, DocType, FailureKind, FieldStatus
from mdcontract.extraction import ExtractionResult, Field
from mdcontract.layout import load_run_dir
from PIL import Image, ImageDraw
from pydantic import JsonValue

import mda.extract.finish as finish
import mda.jobs as jobs
from mda.batch import BatchError, app_commit, publish, run_extract_batch
from mda.cli import main, output_problem
from mda.config import ConfigError, parse_config
from mda.extract import ExtractOptions, ExtractOutcome, Failure, ProviderMeta, Success
from mda.extract.fake import FakeExtractor, FakeOutcome, model_text
from mda.extract.finish import MalformedOutput, outcome_from_model_output, parse_model_output
from mda.extract.replay import RecordedOutcome, ReplayExtractor, make_record, write_record
from mda.jobs import acquire_worker_lock, run_worker, worker_lock
from mda.models import Document, Extraction, Job
from mda.pages import RejectReason, UploadFile, UploadRejected, prepare_upload, scalable
from tests.samples import png
from tests.test_extract_batch import MDA, check_run, clean_env, make_batch
from tests.test_extract_finish import example_text
from tests.test_jobs import fresh, new_document, run_jobs, stored_pages

FAKE = parse_config({"extractor": "fake"})
META = ProviderMeta("api.example.invalid", "model-x", "req-1")
USAGE = {"input_tokens": 7797, "output_tokens": 300}


def _job(document: Document) -> Job:
    return Job.objects.filter(document=document).order_by("-id")[0]


def _raw_json(data: Path, job: Job) -> JsonValue:
    assert job.raw_response_path is not None
    value: JsonValue = json.loads((data / job.raw_response_path).read_text(encoding="utf-8"))
    return value


# --- 1: replay records carry the provider's classification ------------------------------


@pytest.mark.parametrize(
    ("recorded", "text", "kind"),
    [
        (
            RecordedOutcome.TRUNCATED,
            model_text(DocType.DELIVERY_NOTE, 1, "x"),
            FailureKind.TRUNCATED,
        ),
        (RecordedOutcome.REFUSAL, "", FailureKind.REFUSAL),
    ],
)
def test_item1_failure_records_fail_with_their_kind(
    app_db: Path, tmp_path: Path, recorded: RecordedOutcome, text: str, kind: FailureKind
) -> None:
    # The truncated record holds text that is a valid result: the stored
    # classification decides, not the text.
    parse_model_output(model_text(DocType.DELIVERY_NOTE, 1, "x"), 1)
    store = tmp_path / "store"
    document = new_document(shade=31)
    pages = stored_pages(document, app_db)
    raw: JsonValue = {"stop_reason": recorded.value, "content": [{"type": "text", "text": text}]}
    write_record(store, make_record(pages, recorded, text, raw, USAGE, META))
    config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    run_jobs(ReplayExtractor(store), config)
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", kind.value)
    assert Extraction.objects.count() == 0
    assert fresh(document).status == DocStatus.READ_FAILED.value
    assert _raw_json(app_db, job) == raw
    assert job.usage == USAGE
    assert job.provider_host == META.provider_host

    batch = tmp_path / "batch"
    (batch / "d1").mkdir(parents=True)
    (batch / "d1" / "p1.png").write_bytes(pages[0])
    out = tmp_path / "out"
    [doc] = run_extract_batch(batch, config, out, ReplayExtractor(store), "unknown")
    assert doc.failure is not None
    assert doc.failure.kind is kind
    assert load_run_dir(out).docs[0].failure == doc.failure


def test_item1_record_needs_its_classification(tmp_path: Path) -> None:
    pages = [png(shade=32)]
    record = make_record(pages, RecordedOutcome.SUCCESS, example_text(), {}, None, None)
    data = json.loads(record.model_dump_json())
    assert data["format_version"] == 2
    del data["outcome"]
    path = tmp_path / f"{record.key}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    outcome = ReplayExtractor(tmp_path).extract(pages, ExtractOptions(None, 2296))
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert "unreadable" in outcome.detail


# --- 2: fake outcome keys are page hashes -------------------------------------------------


@pytest.mark.parametrize(
    "key",
    ["invoice-784.png", "pages/q3v8m/p1.png", "ab", "A" * 64, "g" * 64, "a" * 63, " " + "a" * 64],
)
def test_item2_fake_keys_must_be_page_hashes(key: str) -> None:
    with pytest.raises(ConfigError):
        parse_config({"extractor": "fake", "fake_outcomes": {key: "timeout"}})
    with pytest.raises(ValueError, match="page-list hash"):
        FakeExtractor(by_pages={key: FakeOutcome.TIMEOUT})


def test_item2_hash_keys_are_accepted() -> None:
    key = "0123456789abcdef" * 4
    config = parse_config({"extractor": "fake", "fake_outcomes": {key: "timeout"}})
    assert config.fake_outcomes == {key: FakeOutcome.TIMEOUT}
    FakeExtractor(by_pages={key: FakeOutcome.TIMEOUT})


# --- 3: a transient database error while recording ---------------------------------------

Predicate = Callable[[str, object], bool]


@contextmanager
def failing_sql(predicate: Predicate, times: int = 1) -> Iterator[list[str]]:
    """Raise ``OperationalError('database is locked')`` on the first ``times``
    statements that match ``predicate``."""
    hits: list[str] = []

    def wrapper(
        execute: Callable[[str, object, bool, dict[str, object]], object],
        sql: str,
        params: object,
        many: bool,
        context: dict[str, object],
    ) -> object:
        if len(hits) < times and predicate(sql, params):
            hits.append(sql)
            raise OperationalError("database is locked")
        return execute(sql, params, many, context)

    with connection.execute_wrapper(wrapper):
        yield hits


def refusal_update(sql: str, params: object) -> bool:
    values = list(params) if isinstance(params, list | tuple) else []
    return sql.startswith('UPDATE "mda_job"') and "refusal" in values


def extraction_insert(sql: str, params: object) -> bool:
    return sql.startswith('INSERT INTO "mda_extraction"')


def test_item3_failure_survives_one_locked_write(app_db: Path) -> None:
    document = new_document(shade=41)
    with failing_sql(refusal_update) as hits:
        [result] = run_jobs(FakeExtractor(FakeOutcome.REFUSAL))
    assert len(hits) == 1
    assert result.failure_kind is FailureKind.REFUSAL
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", "refusal")
    assert job.raw_response_path is not None
    assert (app_db / job.raw_response_path).is_file()
    assert Extraction.objects.count() == 0
    assert fresh(document).status == DocStatus.READ_FAILED.value


def test_item3_batch_keeps_the_refusal(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1})
    content: dict[str, JsonValue] = {"extractor": "fake", "fake_default": "refusal"}
    config = parse_config(content)
    out = tmp_path / "out"
    with failing_sql(refusal_update) as hits:
        run_extract_batch(batch, config, out, FakeExtractor(FakeOutcome.REFUSAL), "unknown")
    assert len(hits) == 1
    run = check_run(out, pages, content)
    assert run.docs[0].failure is not None
    assert run.docs[0].failure.kind is FailureKind.REFUSAL


def test_item3_success_survives_one_locked_write(app_db: Path) -> None:
    document = new_document(shade=42)
    with failing_sql(extraction_insert) as hits:
        [result] = run_jobs(FakeExtractor())
    assert len(hits) == 1
    assert result.status.value == "succeeded"
    assert Extraction.objects.filter(document=document).count() == 1
    assert fresh(document).status == DocStatus.REVIEW.value


def test_item3_retries_are_bounded(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "RECORD_WAIT_SECONDS", 0.0)
    document = new_document(shade=43)
    with (
        failing_sql(refusal_update, times=1000) as hits,
        pytest.raises(OperationalError),
    ):
        run_jobs(FakeExtractor(FakeOutcome.REFUSAL))
    assert len(hits) == jobs.RECORD_ATTEMPTS
    # Left running for the next worker, which records it as interrupted.
    assert _job(document).status == "running"


# --- 4: publishing the output folder ------------------------------------------------------


class OutTouchingExtractor:
    """Runs ``action`` once during the first call, then answers like the fake."""

    def __init__(self, action: Callable[[], None]) -> None:
        self.action: Callable[[], None] | None = action

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        if self.action is not None:
            self.action()
            self.action = None
        return FakeExtractor().extract(pages, opts)


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_item4_a_file_appears_in_out_during_the_run(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    make_batch(batch, {"d1": 1, "d2": 1})
    out = tmp_path / "out"

    def add() -> None:
        out.mkdir()
        (out / "other.txt").write_text("theirs\n", encoding="utf-8")

    with pytest.raises(BatchError, match="not published"):
        run_extract_batch(batch, FAKE, out, OutTouchingExtractor(add), "unknown")
    assert _tree(out) == {"other.txt": b"theirs\n"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["batch", "data", "out"]


def test_item4_another_run_published_first(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    make_batch(batch, {"d1": 1})
    theirs = tmp_path / "theirs"
    run_extract_batch(batch, FAKE, theirs, FakeExtractor(), "a" * 40)
    expected = _tree(theirs)
    out = tmp_path / "out"

    def publish() -> None:
        shutil.copytree(theirs, out)

    with pytest.raises(BatchError, match="not published"):
        run_extract_batch(batch, FAKE, out, OutTouchingExtractor(publish), "b" * 40)
    assert _tree(out) == expected
    assert load_run_dir(out).run.app_commit == "a" * 40


def test_item4_two_processes_one_out(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 2, "d2": 1})
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    env = clean_env(tmp_path)
    args = [str(MDA), "extract-batch", str(batch), "--config", str(config_file), "--out", str(out)]
    runs = [
        subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(2)
    ]
    codes = [run.wait(timeout=120) for run in runs]
    for run in runs:
        run.communicate()
    assert sorted(code == 0 for code in codes) == [False, True], codes
    check_run(out, pages, {"extractor": "fake"})
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "batch",
        "config.json",
        "out",
        "tmpdir",
    ]


# --- 5: decoder limits and unexpected errors are malformed --------------------------------

HUGE_INT = (
    '{"schema_version": "1", "doc_type": "delivery_note", "header": '
    + "9" * 4500
    + ', "lines": []}'
)
DEEP = "[" * 20000 + "]" * 20000


@pytest.mark.parametrize("text", [HUGE_INT, DEEP], ids=["4500-digit integer", "20000 levels"])
def test_item5_decoder_limits_are_malformed(text: str) -> None:
    with pytest.raises(MalformedOutput):
        parse_model_output(text, 1)
    outcome = outcome_from_model_output(text, 1, b"raw", USAGE, META)
    assert isinstance(outcome, Failure)
    assert (outcome.kind, outcome.raw_response, outcome.usage, outcome.provider_meta) == (
        FailureKind.MALFORMED,
        b"raw",
        USAGE,
        META,
    )


def test_item5_unexpected_error_in_post_processing_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(model: object) -> ExtractionResult:
        raise KeyError("surprise")

    monkeypatch.setattr(finish, "to_stored", broken)
    outcome = outcome_from_model_output(example_text(), 2, b"raw", USAGE, META)
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.MALFORMED
    assert "KeyError" in outcome.detail
    assert (outcome.raw_response, outcome.usage, outcome.provider_meta) == (b"raw", USAGE, META)


def test_item5_worker_and_batch_keep_raw_and_usage(app_db: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"dhuge": 1, "ddeep": 1})
    texts = {"dhuge": HUGE_INT, "ddeep": DEEP}
    documents = {}
    for ident, text in texts.items():
        raw: JsonValue = {"ident": ident}
        write_record(
            store, make_record(pages[ident], RecordedOutcome.SUCCESS, text, raw, USAGE, META)
        )
        documents[ident] = jobs.upload([UploadFile("p1.png", pages[ident][0])], actor="t")
    config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    run_jobs(ReplayExtractor(store), config)
    for ident, document in documents.items():
        job = _job(document)
        assert (job.status, job.failure_kind) == ("failed", "malformed"), ident
        assert _raw_json(app_db, job) == {"ident": ident}
        assert job.usage == USAGE
    assert Extraction.objects.count() == 0
    out = tmp_path / "out"
    outputs = run_extract_batch(batch, config, out, ReplayExtractor(store), "unknown")
    assert [o.failure.kind if o.failure else None for o in outputs] == [FailureKind.MALFORMED] * 2


# --- 7, 8, 9: page images -----------------------------------------------------------------


def _image(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize(("value", "grey"), [(0, 0), (32768, 128), (65535, 255), (8000, 31)])
def test_item7_sixteen_bit_png_larger_than_the_box(value: int, grey: int) -> None:
    buffer = io.BytesIO()
    Image.new("I;16", (2000, 3000), value).save(buffer, "PNG")
    page = prepare_upload([UploadFile("g.png", buffer.getvalue())]).pages[0]
    image = _image(page.data)
    assert image.size == (1531, 2296)
    pixel = image.convert("L").getpixel((700, 1100))
    assert pixel == pytest.approx(grey, abs=1)


def test_item7_sixteen_bit_png_in_the_box_keeps_its_bytes() -> None:
    buffer = io.BytesIO()
    Image.new("I;16", (1000, 1400), 32768).save(buffer, "PNG")
    data = buffer.getvalue()
    assert prepare_upload([UploadFile("g.png", data)]).pages[0].data == data


def test_item7_modes_that_cannot_be_scaled_are_refused() -> None:
    # PNG and JPEG files do not open in a float mode; the rule is checked directly.
    with pytest.raises(UploadRejected) as unsupported:
        scalable(Image.new("F", (10, 10), 0.5), "f.png")
    assert unsupported.value.reason is RejectReason.UNREADABLE


def _exif_jpeg(size: tuple[int, int], orientation: int) -> bytes:
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).rectangle((10, 10, size[0] // 3, size[1] // 6), fill="black")
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif.tobytes(), quality=90)
    return buffer.getvalue()


def test_item8_exif_orientation_is_applied_before_scaling() -> None:
    # 4032 x 3024 stored, orientation 6: shown as a 3024 x 4032 portrait photo with
    # the mark at its top right.
    page = prepare_upload([UploadFile("phone.jpg", _exif_jpeg((4032, 3024), 6))]).pages[0]
    image = _image(page.data)
    assert image.format == "JPEG"
    assert image.size == (1624, 2165) == (page.width, page.height)
    rgb = image.convert("RGB")
    assert rgb.getpixel((1500, 300)) == pytest.approx((0, 0, 0), abs=40)
    assert rgb.getpixel((100, 300)) == pytest.approx((255, 255, 255), abs=40)
    assert image.getexif().get(0x0112) in (None, 1)


def test_item8_small_exif_jpeg_keeps_its_bytes() -> None:
    data = _exif_jpeg((1200, 900), 6)
    assert prepare_upload([UploadFile("s.jpg", data)]).pages[0].data == data


def _mpo(size: tuple[int, int]) -> bytes:
    first = Image.new("RGB", size, "white")
    ImageDraw.Draw(first).rectangle((5, 5, 40, 40), fill="black")
    second = Image.new("RGB", size, "grey")
    buffer = io.BytesIO()
    first.save(buffer, "MPO", save_all=True, append_images=[second])
    return buffer.getvalue()


def test_item9_mpo_is_a_jpeg() -> None:
    small = _mpo((600, 800))
    assert _image(small).format == "MPO"
    page = prepare_upload([UploadFile("cam.jpg", small)]).pages[0]
    assert (page.data, page.extension) == (small, "jpg")
    big = prepare_upload([UploadFile("cam.jpg", _mpo((2000, 3000)))]).pages[0]
    assert big.extension == "jpg"
    assert _image(big.data).format == "JPEG"
    assert (big.width, big.height) == (1531, 2296)


# --- 10, 11: what the extractor returns is checked ----------------------------------------


class ReturnsOutcome:
    def __init__(self, make: Callable[[list[bytes], ExtractOptions], ExtractOutcome]) -> None:
        self.make = make

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        return self.make(pages, opts)


def constructed(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    result = ExtractionResult.model_construct(
        schema_version="1", doc_type=DocType.DELIVERY_NOTE, header=object(), lines=[]
    )
    return Success(result, b"raw-bytes", None, None)


def text_kind(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    failure = Failure(FailureKind.TIMEOUT, "str kind", b"raw")
    object.__setattr__(failure, "kind", "timeout")
    return failure


def text_raw(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    ok = FakeExtractor().extract(pages, opts)
    assert isinstance(ok, Success)
    object.__setattr__(ok, "raw_response", "not bytes")
    return ok


def bad_usage(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    ok = FakeExtractor().extract(pages, opts)
    assert isinstance(ok, Success)
    object.__setattr__(ok, "usage", {"input_tokens": "many"})
    return ok


def empty_raw(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    ok = FakeExtractor().extract(pages, opts)
    assert isinstance(ok, Success)
    return Success(ok.result, b"", ok.usage, ok.provider_meta)


@pytest.mark.parametrize(
    ("make", "kind"),
    [
        (constructed, FailureKind.MALFORMED),
        (text_kind, FailureKind.PROVIDER_ERROR),
        (text_raw, FailureKind.PROVIDER_ERROR),
        (bad_usage, FailureKind.PROVIDER_ERROR),
        (empty_raw, FailureKind.INTERRUPTED),
    ],
    ids=["model_construct result", "text kind", "text raw", "bad usage", "empty raw"],
)
def test_item10_11_bad_outcomes_fail_the_job(
    app_db: Path, make: Callable[[list[bytes], ExtractOptions], ExtractOutcome], kind: FailureKind
) -> None:
    document = new_document(shade=61)
    [result] = run_jobs(ReturnsOutcome(make))
    assert result.failure_kind is kind
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", kind.value)
    assert Extraction.objects.count() == 0
    assert fresh(document).status == DocStatus.READ_FAILED.value


def test_item10_one_bad_document_does_not_stop_the_batch(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"a1": 1, "b2": 1, "c3": 1})
    bad = pages["b2"]

    def one_bad(received: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        if received == bad:
            return constructed(received, opts)
        return FakeExtractor().extract(received, opts)

    out = tmp_path / "out"
    outputs = run_extract_batch(batch, FAKE, out, ReturnsOutcome(one_bad), "unknown")
    kinds = {o.doc: (o.failure.kind if o.failure else None) for o in outputs}
    assert kinds == {"a1": None, "b2": FailureKind.MALFORMED, "c3": None}
    load_run_dir(out)


def test_item11_replay_record_without_raw_response(app_db: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    document = new_document(shade=62)
    pages = stored_pages(document, app_db)
    text = model_text(DocType.DELIVERY_NOTE, 1, "x")
    write_record(store, make_record(pages, RecordedOutcome.SUCCESS, text, None, None, None))
    config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    run_jobs(ReplayExtractor(store), config)
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", "interrupted")
    assert Extraction.objects.count() == 0


# --- 12: non-JSON numbers in the configuration ---------------------------------------------


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_item12_non_json_numbers_are_config_errors(tmp_path: Path, number: str) -> None:
    key = "0123456789abcdef" * 4
    for text in (
        f'{{"extractor": "replay", "replay_dir": {number}}}',
        f'{{"extractor": "fake", "fake_outcomes": {{"{key}": {number}}}}}',
        f'{{"extractor": "fake", "max_long_edge": {number}}}',
    ):
        config_file = tmp_path / "config.json"
        config_file.write_text(text, encoding="utf-8")
        batch = tmp_path / "batch"
        batch.mkdir(exist_ok=True)
        out = tmp_path / "out"
        args = ["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)]
        assert main(args) == 2, text
        assert not out.exists()
        with pytest.raises(ConfigError):
            parse_config(json.loads(text))


# --- 13: the folder of a raw response file is synced --------------------------------------


def test_item13_folder_is_synced_after_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[str] = []
    real_fsync = os.fsync
    real_replace = os.replace

    def fsync(fd: int) -> None:
        synced.append("folder" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real_fsync(fd)

    def replace(src: str | Path, dst: str | Path) -> None:
        synced.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    jobs.write_atomic(tmp_path / "responses" / "job-1.raw", b"raw")
    assert synced == ["file", "replace", "folder"]
    assert (tmp_path / "responses" / "job-1.raw").read_bytes() == b"raw"


# --- 14: the worker lock lives in the database's data folder ------------------------------


def test_item14_lock_has_no_folder_argument(tmp_path: Path) -> None:
    assert list(inspect.signature(acquire_worker_lock).parameters) == []
    assert list(inspect.signature(worker_lock).parameters) == []
    assert "folder" not in inspect.signature(run_worker).parameters
    elsewhere = tmp_path / "elsewhere"
    with override_settings(DATA_DIR=elsewhere), worker_lock() as lock:
        assert lock.path == elsewhere / "worker.lock"
        assert lock.path.is_file()


# --- 15: a commit with uncommitted changes is marked ----------------------------------------


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_item15_dirty_work_tree_is_marked(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "first")
    head = _git(repo, "rev-parse", "HEAD")
    assert app_commit(repo) == head
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    assert app_commit(repo) == f"{head}-dirty"
    _git(repo, "checkout", "-q", "--", "a.txt")
    assert app_commit(repo) == head
    (repo / "new.txt").write_text("untracked\n", encoding="utf-8")
    assert app_commit(repo) == f"{head}-dirty"
    assert app_commit(tmp_path / "nowhere") == "unknown"


# === Second review round (fix list 2, items 1 to 9; names start with r2_) ===========


def _fake_success(pages: list[bytes], opts: ExtractOptions) -> Success:
    ok = FakeExtractor().extract(pages, opts)
    assert isinstance(ok, Success)
    return ok


# --- r2 1: a constructed result whose serialisation would hide a bad value -----------------


def nested_nan(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    ok = _fake_success(pages, opts)
    bad = Field.model_construct(
        status=FieldStatus.READ, value="X", evidence_text="X", page=float("nan"), bbox=None
    )
    header = ok.result.header.model_copy(update={"doc_number": bad})
    return Success(ok.result.model_copy(update={"header": header}), ok.raw_response, None, None)


def test_r2_item1_nested_nan_is_malformed(app_db: Path) -> None:
    document = new_document(shade=71)
    expected_raw = _fake_success(stored_pages(document, app_db), ExtractOptions(None, 2296))
    [result] = run_jobs(ReturnsOutcome(nested_nan))
    assert result.failure_kind is FailureKind.MALFORMED
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", "malformed")
    assert job.raw_response_path is not None
    assert (app_db / job.raw_response_path).read_bytes() == expected_raw.raw_response
    assert Extraction.objects.count() == 0
    assert fresh(document).status == DocStatus.READ_FAILED.value


# --- r2 2: provider text with lone surrogates ----------------------------------------------

SURROGATE_RAW = b'{"stop_reason": "refusal", "note": "\\ud800"}'


def test_r2_item2_lone_surrogates_are_stored_safely(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"a1": 1, "b2": 1})

    def first_refuses(received: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        if received == pages["a1"]:
            meta = ProviderMeta("host\ud800.invalid", "model\udfff", "req\ud800")
            return Failure(
                FailureKind.REFUSAL, "refused \ud800 here", SURROGATE_RAW, {"tok\udc00": 3}, meta
            )
        return FakeExtractor().extract(received, opts)

    out = tmp_path / "out"
    outputs = run_extract_batch(batch, FAKE, out, ReturnsOutcome(first_refuses), "unknown")
    first, second = outputs
    assert first.failure is not None
    assert first.failure.kind is FailureKind.REFUSAL
    assert first.failure.detail == "refused � here"
    assert second.extraction is not None
    assert load_run_dir(out).docs == outputs
    job = Job.objects.get(failure_kind="refusal")
    assert (job.provider_host, job.model_id, job.request_id) == (
        "host�.invalid",
        "model�",
        "req�",
    )
    assert job.usage == {"tok�": 3}
    assert job.raw_response_path is not None
    assert (app_db / job.raw_response_path).read_bytes() == SURROGATE_RAW


# --- r3 1: --out is resolved through symbolic links before ".." ----------------------------


def _link_setup(tmp_path: Path) -> tuple[Path, Path, Path]:
    """``link`` points at ``real/inner``; ``link/../dest`` is ``real/dest`` on disk, not
    ``dest`` next to ``link``."""
    inner = tmp_path / "real" / "inner"
    inner.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(inner, target_is_directory=True)
    return link / ".." / "dest", tmp_path / "real" / "dest", tmp_path / "dest"


def test_r3_item1_publish_follows_a_linked_parent(tmp_path: Path) -> None:
    out, actual, lexical = _link_setup(tmp_path)
    publish({"run.json": "{}\n"}, out)
    assert sorted(p.name for p in actual.iterdir()) == ["run.json"]
    assert not lexical.exists()


def test_r3_item1_command_follows_a_linked_parent(tmp_path: Path) -> None:
    out, actual, lexical = _link_setup(tmp_path)
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1})
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    done = subprocess.run(
        [str(MDA), "extract-batch", str(batch), "--config", str(config_file), "--out", str(out)],
        env=clean_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    check_run(actual, pages, {"extractor": "fake"})
    assert not lexical.exists()


# --- r4: --out must be a path that does not exist ------------------------------------------
# (fix list 4. Replaces the round 2 and 3 tests of an empty destination, the current
# folder check and the copied mode.)


def _snapshot(root: Path) -> list[tuple[str, int, int, int, str]]:
    """Every entry under ``root``: path, inode, mode, size, and link target or a
    content hash. Equal snapshots mean nothing changed."""
    entries: list[tuple[str, int, int, int, str]] = []
    for path in sorted(root.rglob("*")):
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            what = "link:" + os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            what = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            what = "folder"
        entries.append((str(path.relative_to(root)), info.st_ino, info.st_mode, info.st_size, what))
    return entries


def _prepare_command(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text('{"extractor": "fake"}', encoding="utf-8")
    (tmp_path / "batch").mkdir(exist_ok=True)


def _out_command(tmp_path: Path, out: str) -> int:
    """``main`` with ``--out out``; only for values it refuses before any work."""
    config_file = tmp_path / "config.json"
    batch = tmp_path / "batch"
    return main(["extract-batch", str(batch), "--config", str(config_file), "--out", out])


def _make_existing(tmp_path: Path, kind: str) -> Path:
    out = tmp_path / "out"
    if kind == "empty folder":
        out.mkdir()
    elif kind == "folder with a file":
        out.mkdir()
        (out / "theirs.txt").write_text("keep\n", encoding="utf-8")
    elif kind == "file":
        out.write_text("keep\n", encoding="utf-8")
    elif kind == "link to an empty folder":
        (tmp_path / "elsewhere").mkdir()
        out.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    elif kind == "broken link":
        out.symlink_to(tmp_path / "missing")
    else:
        raise AssertionError(kind)
    return out


EXISTING = ["empty folder", "folder with a file", "file", "link to an empty folder", "broken link"]


@pytest.mark.parametrize("kind", EXISTING)
def test_r4_existing_out_is_refused(tmp_path: Path, kind: str) -> None:
    out = _make_existing(tmp_path, kind)
    _prepare_command(tmp_path)
    before = _snapshot(tmp_path)
    assert _out_command(tmp_path, str(out)) == 2
    with pytest.raises(BatchError, match="already exists"):
        publish({"run.json": "{}\n"}, out)
    assert _snapshot(tmp_path) == before


def test_r4_current_folder_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The test process goes into an empty folder and runs the command as its child
    # with ``--out .``; nothing may replace or fill its current folder.
    batch = tmp_path / "batch"
    make_batch(batch, {"d1": 1})
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    here = tmp_path / "here"
    here.mkdir()
    env = clean_env(tmp_path)
    monkeypatch.chdir(here)
    before = _snapshot(tmp_path)
    inode = os.stat(".").st_ino
    done = subprocess.run(
        [str(MDA), "extract-batch", str(batch), "--config", str(config_file), "--out", "."],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 2, done.stderr
    assert "nothing written" in done.stderr
    assert os.listdir(".") == []
    assert os.stat(".").st_ino == os.stat(here).st_ino == inode
    assert _snapshot(tmp_path) == before
    with pytest.raises(BatchError):
        publish({"run.json": "{}\n"}, Path("."))
    assert _snapshot(tmp_path) == before


def test_r4_case_alias_of_the_current_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = tmp_path / "empty"
    here.mkdir()
    alias = tmp_path / "EMPTY"
    if not alias.exists() or not os.path.samefile(alias, here):
        pytest.skip("this volume tells letter case apart")
    monkeypatch.chdir(here)
    _prepare_command(tmp_path)
    before = _snapshot(tmp_path)
    assert _out_command(tmp_path, str(alias)) == 2
    with pytest.raises(BatchError, match="already exists"):
        publish({"run.json": "{}\n"}, alias)
    assert _snapshot(tmp_path) == before
    assert os.listdir(".") == []


@pytest.mark.parametrize("out", [".", "..", "sub/.", "sub/..", "/", ""])
def test_r4_last_name_must_be_a_new_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], out: str
) -> None:
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    _prepare_command(tmp_path)
    before = _snapshot(tmp_path)
    assert _out_command(tmp_path, out) == 2
    assert "last name of --out" in capsys.readouterr().err
    with pytest.raises(BatchError, match="last name of --out"):
        publish({"run.json": "{}\n"}, out)
    assert _snapshot(tmp_path) == before


def test_r4_parent_must_be_a_reachable_folder(tmp_path: Path) -> None:
    # ``<link to a file>/../x``: the kernel cannot go through a file, so this is not
    # the folder next to the file (where a textual or resolved reading would put it).
    target = tmp_path / "files" / "a.txt"
    target.parent.mkdir()
    target.write_text("x\n", encoding="utf-8")
    file_link = tmp_path / "file-link"
    file_link.symlink_to(target)
    _prepare_command(tmp_path)
    before = _snapshot(tmp_path)
    for out in (f"{file_link}/../x", f"{tmp_path}/missing/x", f"{target}/x"):
        assert _out_command(tmp_path, out) == 2, out
        with pytest.raises(BatchError):
            publish({"run.json": "{}\n"}, Path(out))
    assert _snapshot(tmp_path) == before


@contextmanager
def watched_publish(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, str, int]]]:
    """Record every ``chmod`` (path, mode) and the staging folder's mode at the moment
    of the ``rename``."""
    calls: list[tuple[str, str, int]] = []
    real_chmod = os.chmod
    real_rename = os.rename

    def chmod(path: str | Path, mode: int, **kwargs: object) -> None:
        calls.append(("chmod", str(path), mode))
        real_chmod(path, mode)

    def rename(src: str | Path, dst: str | Path) -> None:
        calls.append(("rename", str(dst), stat.S_IMODE(os.stat(src).st_mode)))
        real_rename(src, dst)

    monkeypatch.setattr(os, "chmod", chmod)
    monkeypatch.setattr(os, "rename", rename)
    yield calls


def test_r4_published_folder_is_private_and_loads(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1, "d2": 2})
    out = tmp_path / "out"
    with watched_publish(monkeypatch) as calls:
        run_extract_batch(batch, FAKE, out, FakeExtractor(), "unknown")
    # One rename of the private staging folder, and no mode change anywhere.
    assert calls == [("rename", str(out), 0o700)]
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    check_run(out, pages, {"extractor": "fake"})


def test_r4_empty_folder_appearing_during_the_run_is_kept(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    make_batch(batch, {"d1": 1})
    out = tmp_path / "out"

    def appear() -> None:
        out.mkdir()

    with pytest.raises(BatchError, match="not published"):
        run_extract_batch(batch, FAKE, out, OutTouchingExtractor(appear), "unknown")
    assert out.is_dir()
    assert os.listdir(out) == []
    assert [p.name for p in tmp_path.iterdir() if ".mda-" in p.name] == []


def test_r4_failed_rename_leaves_no_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Baseline coverage: the staging folder stays writable here, so cleanup without
    # restoring write permission would pass too. The regression check for that is
    # ``test_r4_read_only_staging_is_still_removed``.
    def refuse(src: str | Path, dst: str | Path) -> None:
        raise OSError(errno.EEXIST, "appeared meanwhile")

    monkeypatch.setattr(os, "rename", refuse)
    with pytest.raises(BatchError, match="not published"):
        publish({"run.json": "{}\n", "doc-a.json": "{}\n"}, tmp_path / "out")
    assert list(tmp_path.iterdir()) == []


def test_r4_read_only_staging_is_still_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression check: a staging folder that lost its write permission (here: just
    # before a failed rename) is made writable again before it is removed. The call
    # record catches a missing chmod also where the runner could delete anyway
    # (a privileged user).
    real_chmod = os.chmod
    real_rmtree = shutil.rmtree
    calls: list[tuple[str, str]] = []
    staged: list[str] = []

    def refuse(src: str | Path, dst: str | Path) -> None:
        staged.append(str(src))
        real_chmod(src, 0o555)
        raise OSError(errno.EXDEV, "cannot rename")

    def chmod(path: str | Path, mode: int, **kwargs: object) -> None:
        calls.append(("chmod", f"{path}:{mode:o}"))
        real_chmod(path, mode)

    def rmtree(path: str | Path, *args: object, **kwargs: object) -> None:
        calls.append(("rmtree", str(path)))
        real_rmtree(path)

    monkeypatch.setattr(os, "rename", refuse)
    monkeypatch.setattr(os, "chmod", chmod)
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    with pytest.raises(BatchError, match="not published"):
        publish({"run.json": "{}\n", "doc-a.json": "{}\n"}, tmp_path / "out")
    [staging] = staged
    assert calls == [("chmod", f"{staging}:700"), ("rmtree", staging)]
    assert list(tmp_path.iterdir()) == []


# --- r5 1: the last lookup must find nothing, not fail --------------------------------------


def test_r5_item1_failed_last_lookup_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    real_lstat = os.lstat
    renames: list[str] = []

    def lstat(path: str | Path, *args: object, **kwargs: object) -> os.stat_result:
        if os.fspath(path) == str(out):
            raise OSError(errno.EIO, "input/output error")
        return real_lstat(path)

    def rename(src: str | Path, dst: str | Path) -> None:
        renames.append(str(dst))

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(BatchError, match="not published"):
        publish({"run.json": "{}\n"}, out)
    assert renames == []
    monkeypatch.undo()
    assert list(tmp_path.iterdir()) == []


def test_r5_item1_first_check_refuses_a_failed_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    real_lstat = os.lstat

    def lstat(path: str | Path, *args: object, **kwargs: object) -> os.stat_result:
        if os.fspath(path) == str(out):
            raise OSError(errno.EIO, "input/output error")
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", lstat)
    problem = output_problem(out)
    assert problem is not None
    assert "input/output error" in problem


# --- r5 2: a staging folder that cannot be removed is named ----------------------------------


def test_r5_item2_cleanup_failure_names_the_staging_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged: list[str] = []

    def refuse(src: str | Path, dst: str | Path) -> None:
        staged.append(str(src))
        raise OSError(errno.EXDEV, "cannot rename")

    def rmtree(path: str | Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EACCES, "permission denied", str(path))

    monkeypatch.setattr(os, "rename", refuse)
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    with pytest.raises(BatchError, match="not published") as caught:
        publish({"run.json": "{}\n"}, tmp_path / "out")
    [staging] = staged
    message = str(caught.value)
    assert staging in message
    assert "permission denied" in message
    assert "left behind" in message


# --- r2 5: a configuration value of the wrong JSON type -------------------------------------


def _config_exit(tmp_path: Path, text: str) -> int:
    config_file = tmp_path / "config.json"
    config_file.write_text(text, encoding="utf-8")
    batch = tmp_path / "batch"
    batch.mkdir()
    out = tmp_path / "out"
    code = main(["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)])
    assert not out.exists()
    return code


@pytest.mark.parametrize(
    "text",
    ['{"extractor": ["fake"]}', '{"extractor": [NaN]}', '{"extractor": {"kind": "fake"}}'],
)
def test_r2_item5_type_check_order_regression(tmp_path: Path, text: str) -> None:
    # Regression check for the order of the checks: a list or an object reached
    # the set lookup before the type check and raised TypeError (exit 1).
    assert _config_exit(tmp_path, text) == 2
    with pytest.raises(ConfigError):
        parse_config(json.loads(text))


@pytest.mark.parametrize("text", ['{"extractor": 3}', '{"extractor": null}'])
def test_r2_item5_scalar_values_follow_the_command_contract(tmp_path: Path, text: str) -> None:
    # Command-contract coverage (exit 2 for a bad configuration). These scalar
    # values were refused before the fix too; they do not detect the regression.
    assert _config_exit(tmp_path, text) == 2
    with pytest.raises(ConfigError):
        parse_config(json.loads(text))


# --- r2 6: a result of another class ----------------------------------------------------------


class LookAlike:
    """Not an ExtractionResult, but serialises to a valid one."""

    def __init__(self, text: str) -> None:
        self.text = text

    def model_dump_json(self, **kwargs: object) -> str:
        return self.text


def look_alike(pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
    ok = _fake_success(pages, opts)
    parse_model_output(ok.raw_response.decode(), len(pages))
    success = Success(ok.result, ok.raw_response, ok.usage, ok.provider_meta)
    object.__setattr__(success, "result", LookAlike(ok.result.model_dump_json()))
    return success


def test_r2_item6_result_of_another_class_is_malformed(app_db: Path) -> None:
    document = new_document(shade=72)
    [result] = run_jobs(ReturnsOutcome(look_alike))
    assert result.failure_kind is FailureKind.MALFORMED
    assert "not an ExtractionResult" in _job(document).failure_detail
    assert Extraction.objects.count() == 0
    assert fresh(document).status == DocStatus.READ_FAILED.value


# --- r2 7: untracked files count even when git is told not to show them -------------------


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_r2_item7_untracked_file_is_dirty_whatever_the_setting(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "status.showUntrackedFiles", "no")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "first")
    head = _git(repo, "rev-parse", "HEAD")
    assert app_commit(repo) == head
    (repo / "only-untracked.txt").write_text("new\n", encoding="utf-8")
    assert _git(repo, "status", "--porcelain") == ""
    assert app_commit(repo) == f"{head}-dirty"


# --- r2 8: EXIF that Pillow cannot write back ----------------------------------------------

# An EXIF block (orientation 6) from the reviewer's random-corruption trial; the two
# patches are the bytes that differ in the other two samples. Pillow reads the
# orientation of all three but cannot write the block back (``exif_transpose``
# raises AttributeError, TypeError and struct.error).
BROKEN_EXIF = bytes.fromhex(
    "4578696600004d4d002a000000080009010f000c000000060000007a011000250000000800000080"
    "011200030000000100060000011a00050000000100000088011b0005000000010000009001310002"
    "00000009000000980132000200000014000000a28769000400000001000000b68825000400000001"
    "0000019c000000004d616b6572004d6f64656c20580000000048000000010000004800000001536f"
    "667420312e300000323032363a31313a32342031303a30303a30300000029069000200000014000000"
    "d4927c0001000000b4000000e800000000323032363a31313a32342031303a30303a3030004d414b45"
    "524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f5445"
    "4d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b4552"
    "4e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d"
    "414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e4f54454d414b45524e"
    "4f54454d414b45524e4f5445000200010002000000024e0000000002000500000003000001ba000000"
    "0000000025000000010000001e000000010000000000000001"
)
EXIF_PATCHES = [
    {},
    {19: 2, 31: 2, 67: 1, 91: 224, 120: 220, 191: 3, 278: 46},
    {19: 2, 31: 2, 54: 204, 65: 34, 191: 3, 220: 183, 242: 91},
]


def _patched(patch: dict[int, int]) -> bytes:
    data = bytearray(BROKEN_EXIF)
    for at, value in patch.items():
        data[at] = value
    return bytes(data)


@pytest.mark.parametrize("patch", EXIF_PATCHES, ids=["AttributeError", "TypeError", "error"])
def test_r2_item8_broken_exif_is_turned_without_writing_it_back(patch: dict[int, int]) -> None:
    image = Image.new("RGB", (2400, 1700), "white")
    ImageDraw.Draw(image).rectangle((10, 10, 800, 280), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=_patched(patch), quality=80)
    data = buffer.getvalue()
    with Image.open(io.BytesIO(data)) as check:
        assert check.getexif().get(0x0112) == 6
    page = prepare_upload([UploadFile("broken.jpg", data)]).pages[0]
    shown = _image(page.data)
    # Turned as orientation 6 says: a 1700 x 2400 portrait, the mark at the top right.
    assert shown.size == (1624, 2293) == (page.width, page.height)
    rgb = shown.convert("RGB")
    assert rgb.getpixel((1500, 300)) == pytest.approx((0, 0, 0), abs=40)
    assert rgb.getpixel((100, 300)) == pytest.approx((255, 255, 255), abs=40)


# --- r2 9: the staging folder goes away on any exit -----------------------------------------


def test_r2_item9_staging_is_removed_on_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(src: str | Path, dst: str | Path) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "rename", interrupted)
    out = tmp_path / "out"
    with pytest.raises(KeyboardInterrupt):
        publish({"run.json": "{}\n"}, out)
    assert list(tmp_path.iterdir()) == []
