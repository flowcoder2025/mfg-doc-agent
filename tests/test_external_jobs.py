"""The external extractor in the read job layer and ``extract-batch``, in process:
the cost ceiling and ledger (T-EXT 4, K51), the job's provider fields, the raw
response files, the image knob against stored pages, and that the key stays out
of every file, database row, output and failure text.

The in-process runs use the test database (``app_db``), so the data folder and
every database row can be read afterwards; ``tests/test_external_process.py``
runs the ``mda`` command.
"""

import json
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path

import pytest
from django.apps import apps
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from mdcontract.enums import DocStatus, DocType, FailureKind
from mdcontract.layout import load_raw_responses, load_run_dir
from mdcontract.run import RawResponses
from pydantic import JsonValue

from mda import cost, jobs
from mda.batch import run_extract_batch
from mda.config import AppConfig, model_output_schema, parse_config
from mda.digest import page_list_sha256, sha256_hex
from mda.extract import ExtractOptions, Extractor, ExtractOutcome
from mda.extract.external import HINT_SENTENCES, HINT_SEPARATOR, ExternalExtractor, load_prompt
from mda.extract.images import SentImage
from mda.extract.provider_anthropic import CallResult, Report, RequestSettings
from mda.jobs import reread
from mda.models import (
    Document,
    Extraction,
    Job,
    Page,
)
from tests.external_support import (
    FAKE_KEY,
    MODEL,
    external_content,
    find_key,
    good_text,
    make_extractor,
)
from tests.fake_anthropic import (
    FakeProvider,
    Reply,
    Script,
    error_body,
    message,
    mock_transport,
    success_reply,
    text_block,
)
from tests.samples import png
from tests.test_extract_batch import check_run, make_batch
from tests.test_jobs import new_document, run_jobs

MOCK_URL = "https://api.anthropic.com"
# 7,797 input and 2,360 output tokens at 4 and 20 USD per million.
ONE_CALL_USD = Fraction(78388, 1_000_000)


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cost" / "ledger.jsonl"
    path.parent.mkdir()
    path.write_bytes(b"")
    monkeypatch.setenv(cost.LEDGER_ENV, str(path))
    monkeypatch.setattr(jobs, "COST_WARNINGS_SHOWN", set())
    monkeypatch.setattr(jobs, "LEDGER_WRITE_FAILURES", [])
    return path


def seed(path: Path, usd: str) -> None:
    line = {"ts": "2026-11-22T16:45:00Z", "source": "hand-written line", "usd": usd}
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")


def ledger_rows(path: Path) -> list[dict[str, JsonValue]]:
    rows: list[dict[str, JsonValue]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        assert isinstance(row, dict)
        rows.append(row)
    return rows


def mock_setup(script: Script) -> tuple[AppConfig, ExternalExtractor]:
    config = parse_config(external_content(MOCK_URL))
    return config, make_extractor(MOCK_URL, transport=mock_transport(script))


def only_job(document: Document) -> Job:
    return Job.objects.filter(document=document).get()


# --- T-EXT 4: the ceiling ------------------------------------------------------------


def test_t_ext_4_at_the_cap_nothing_is_called(app_db: Path, ledger: Path) -> None:
    """T-EXT 4: 누적 비용이 상한 이상이면 부르지 않고 "비용 상한" 실패로 남는다."""
    seed(ledger, "150")
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    document = new_document(shade=1)
    run_jobs(extractor, config)
    assert script.requests == []
    job = only_job(document)
    assert job.failure_kind == FailureKind.PROVIDER_ERROR.value
    assert job.failure_detail.startswith("cost cap")
    assert (job.provider_host, job.model_id, job.request_id) == ("api.anthropic.com", MODEL, None)
    assert job.raw_response_path is None
    assert Document.objects.get(pk=document.pk).status == DocStatus.READ_FAILED.value
    assert len(ledger_rows(ledger)) == 1


def test_t_ext_4_the_cap_is_checked_before_each_call(
    app_db: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a cap of 0.1 USD: two calls of 0.078 USD each pass the check (0 and
    0.078 are below it), the third finds 0.157 and is not made."""
    monkeypatch.setattr(cost, "COST_CAP_USD", Fraction(1, 10))
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    documents = [new_document(shade=n) for n in range(3)]
    run_jobs(extractor, config)
    assert len(script.requests) == 2
    kinds = [only_job(d).failure_kind for d in documents]
    assert kinds == [None, None, FailureKind.PROVIDER_ERROR.value]
    assert only_job(documents[2]).failure_detail.startswith("cost cap")
    rows = ledger_rows(ledger)
    assert [row["usd"] for row in rows] == ["0.078388", "0.078388"]
    assert cost.CostLedger(ledger).total() == 2 * ONE_CALL_USD


def test_t_ext_4_one_notice_line_over_80_percent(
    app_db: Path, ledger: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """T-EXT 4: 80%를 넘으면 명령의 출력에 알림이 한 줄 나온다."""
    seed(ledger, "119")
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    new_document(shade=1)
    run_jobs(extractor, config)
    assert cost.CostLedger(ledger).total() == 119 + ONE_CALL_USD  # not over 120
    assert capfd.readouterr().err == ""
    seed(ledger, "120.5")
    for shade in (2, 3):
        new_document(shade=shade)
    run_jobs(extractor, config)
    assert len(script.requests) == 3
    notices = [line for line in capfd.readouterr().err.splitlines() if "cost notice" in line]
    assert len(notices) == 1
    assert "80 %" in notices[0]
    assert "150 USD" in notices[0]


@pytest.mark.parametrize(
    "problem", ["unset", "relative", "no folder", "no file", "bad line", "number"]
)
def test_a_ledger_that_cannot_be_read_stops_the_call(
    app_db: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    match problem:
        case "unset":
            monkeypatch.delenv(cost.LEDGER_ENV)
        case "relative":
            monkeypatch.setenv(cost.LEDGER_ENV, "ledger.jsonl")
        case "no folder":
            monkeypatch.setenv(cost.LEDGER_ENV, str(ledger.parent / "missing" / "l.jsonl"))
        case "no file":
            ledger.unlink()
        case "bad line":
            ledger.write_text('{"usd": "1"}\nnot json\n', encoding="utf-8")
        case "number":
            ledger.write_text('{"usd": 0.39}\n', encoding="utf-8")
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    document = new_document(shade=4)
    run_jobs(extractor, config)
    assert script.requests == []
    job = only_job(document)
    assert job.failure_kind == FailureKind.PROVIDER_ERROR.value
    assert job.failure_detail.startswith("cost ledger")
    if problem == "no file":
        # K51: the ledger is never created, so its total cannot restart from 0.
        assert not ledger.exists()


@pytest.mark.parametrize(
    ("reply", "kind", "charged"),
    [
        (success_reply(good_text(1)), None, ONE_CALL_USD),
        (
            Reply(
                "stream",
                message([text_block(good_text(1))], stop_reason="refusal", output_tokens=40),
            ),
            FailureKind.REFUSAL,
            Fraction(7797 * 4 + 40 * 20, 1_000_000),
        ),
        (
            Reply("stream", message([text_block("{")], stop_reason="max_tokens", output_tokens=99)),
            FailureKind.TRUNCATED,
            Fraction(7797 * 4 + 99 * 20, 1_000_000),
        ),
        (success_reply('{"not": "the shape"}'), FailureKind.MALFORMED, ONE_CALL_USD),
        (
            Reply("error", error_body("api_error", "x"), status=500),
            FailureKind.PROVIDER_ERROR,
            None,
        ),
    ],
)
def test_every_call_with_tokens_is_on_the_ledger(
    app_db: Path, ledger: Path, reply: Reply, kind: FailureKind | None, charged: Fraction | None
) -> None:
    script = Script(reply)
    config, extractor = mock_setup(script)
    document = new_document(shade=5)
    run_jobs(extractor, config)
    job = only_job(document)
    assert job.failure_kind == (None if kind is None else kind.value)
    rows = ledger_rows(ledger) if ledger.exists() else []
    if charged is None:
        assert rows == []
        return
    (row,) = rows
    assert cost.parse_usd(row["usd"]) == charged
    assert row["source"] == "mda"
    assert row["config_id"] == config.config_id
    assert (row["provider_host"], row["model_id"]) == ("api.anthropic.com", MODEL)
    assert row["request_id"] == job.request_id
    assert job.usage is not None
    assert row["input_tokens"] == job.usage["input_tokens"]
    assert row["output_tokens"] == job.usage["output_tokens"]


def test_a_retried_call_is_charged_with_the_one_after_it(app_db: Path, ledger: Path) -> None:
    """The first call is cut by its deadline: its input as reported, its output
    counted as max_tokens (16,000), and cut_calls 1; then the second call's tokens."""
    first = Reply(
        "stream",
        message([text_block(good_text(1))], input_tokens=500, output_tokens=7),
        events_before_stall=2,
        stall=10.0,
    )
    script = Script(success_reply(good_text(1)), queue=[first])
    config = parse_config(external_content("http://127.0.0.1:1"))
    with FakeProvider(script) as provider:
        extractor = make_extractor(provider.base_url, call_limit=1, total_limit=10)
        document = new_document(shade=6)
        run_jobs(extractor, config)
    assert len(script.requests) == 2
    job = only_job(document)
    assert job.failure_kind is None
    assert job.usage is not None
    assert job.usage["input_tokens"] == 500 + 7797
    assert job.usage["cut_calls"] == 1
    (row,) = ledger_rows(ledger)
    assert row["input_tokens"] == 500 + 7797
    assert row["output_tokens"] == 16000 + 2360
    assert cost.parse_usd(row["usd"]) == Fraction((500 + 7797) * 4 + (16000 + 2360) * 20, 10**6)


def test_a_cost_that_cannot_be_recorded_fails_the_job_and_stops_the_process(
    app_db: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """A ledger line that cannot be written: the job fails and keeps its raw
    response, the line goes to standard error for a person to add, and every later
    billable call of the process is refused before it is made."""

    def refuse(self: cost.CostLedger, entry: object) -> Fraction:
        raise cost.LedgerError("disk full")

    working_append = cost.CostLedger.append
    monkeypatch.setattr(cost.CostLedger, "append", refuse)
    script = Script(success_reply(good_text(1), request_id="req_lost"))
    config, extractor = mock_setup(script)
    first = new_document(shade=7)
    run_jobs(extractor, config)
    job = only_job(first)
    assert job.failure_kind == FailureKind.PROVIDER_ERROR.value
    assert job.failure_detail.startswith("cost ledger")
    assert "disk full" in job.failure_detail
    assert job.raw_response_path is not None
    assert Extraction.objects.count() == 0
    err = capfd.readouterr().err
    (printed,) = [line for line in err.splitlines() if "add it by hand" in line]
    line = json.loads(printed.split("add it by hand: ", 1)[1])
    assert cost.parse_usd(line["usd"]) == ONE_CALL_USD
    assert line["request_id"] == "req_lost"
    assert FAKE_KEY not in err
    # The ledger works again, but this process makes no further billable call.
    monkeypatch.setattr(cost.CostLedger, "append", working_append)
    second = new_document(shade=8)
    run_jobs(extractor, config)
    assert len(script.requests) == 1
    later = only_job(second)
    assert later.failure_kind == FailureKind.PROVIDER_ERROR.value
    assert "an earlier cost of this process could not be recorded" in later.failure_detail


def test_a_line_that_may_be_written_is_not_to_be_added_twice(
    app_db: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """R6: the line went to the file but syncing it failed. The notice asks to look
    for the line by its time and request ID and add it only when it is missing
    (not "add it by hand" outright); the process still makes no further call."""

    def fail(fd: int) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(cost, "flush_to_disk", fail)
    script = Script(success_reply(good_text(1), request_id="req_maybe"))
    config, extractor = mock_setup(script)
    first = new_document(shade=14)
    run_jobs(extractor, config)
    assert only_job(first).failure_detail.startswith("cost ledger")
    err = capfd.readouterr().err
    (printed,) = [line for line in err.splitlines() if "mda: cost ledger:" in line]
    assert "may already be in the ledger" in printed
    assert "req_maybe" in printed
    assert "add it by hand only if it is missing" in printed
    line = json.loads(printed.rsplit("missing: ", 1)[1])
    assert line["ts"] in printed.split("missing: ")[0]
    # The line is in fact in the ledger, once.
    rows = ledger_rows(ledger)
    assert [row["request_id"] for row in rows] == ["req_maybe"]
    second = new_document(shade=15)
    run_jobs(extractor, config)
    assert len(script.requests) == 1
    assert "an earlier cost" in only_job(second).failure_detail


def test_an_interruption_before_the_next_call_charges_nothing_again(
    app_db: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F4: the first document is read and charged; Ctrl-C comes in the next job
    before its extract runs (while its options are made). The first document's
    tokens are not charged a second time."""
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    new_document(shade=16)
    run_jobs(extractor, config)
    assert len(ledger_rows(ledger)) == 1

    def interrupted(self: AppConfig, doc_type_hint: DocType | None) -> ExtractOptions:
        raise KeyboardInterrupt

    monkeypatch.setattr(AppConfig, "options", interrupted)
    new_document(shade=17)
    with pytest.raises(KeyboardInterrupt):
        run_jobs(extractor, config)
    assert len(script.requests) == 1
    assert len(ledger_rows(ledger)) == 1


def test_a_bad_earlier_ledger_line_still_takes_this_call(app_db: Path, ledger: Path) -> None:
    """The gate read a good ledger; a bad line appears before the call ends: the
    call's line is still written (before the earlier lines are read), the job keeps
    its result, and the next call is refused because the ledger does not read."""
    script = Script(success_reply(good_text(1)))
    config, inner = mock_setup(script)

    class Spoiler:
        def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
            ledger.write_text("not json\n", encoding="utf-8")
            return inner.extract(pages, opts)

    first = new_document(shade=9)
    run_jobs(Spoiler(), config)
    assert only_job(first).failure_kind is None
    assert ledger.read_text(encoding="utf-8").splitlines()[0] == "not json"
    assert json.loads(ledger.read_text(encoding="utf-8").splitlines()[1])["source"] == "mda"
    second = new_document(shade=10)
    run_jobs(Spoiler(), config)
    assert only_job(second).failure_detail.startswith("cost ledger")
    assert len(script.requests) == 1


class Interrupting:
    """A provider layer that reports tokens and then is interrupted (Ctrl-C)."""

    host = "api.anthropic.com"
    settings = RequestSettings(MODEL, 16000, "medium")

    def call(
        self,
        images: Sequence[SentImage],
        system_text: str,
        schema: dict[str, object],
        limit_seconds: float,
        report: Report | None = None,
    ) -> CallResult:
        assert report is not None
        report({"input_tokens": 7797, "output_tokens": 120})
        raise KeyboardInterrupt


def test_an_interrupted_call_is_still_on_the_ledger(app_db: Path, ledger: Path) -> None:
    """Ctrl-C during the call: the tokens the provider reported go on the ledger
    before the interruption goes on (the job stays running for the next worker)."""
    config = parse_config(external_content(MOCK_URL))
    extractor = ExternalExtractor(Interrupting(), load_prompt("v1"), model_output_schema())
    document = new_document(shade=11)
    with pytest.raises(KeyboardInterrupt):
        run_jobs(extractor, config)
    (row,) = ledger_rows(ledger)
    assert (row["input_tokens"], row["output_tokens"]) == (7797, 120)
    assert cost.parse_usd(row["usd"]) == Fraction(7797 * 4 + 120 * 20, 10**6)
    assert only_job(document).status == "running"


def test_tokens_are_kept_when_the_response_cannot_be(app_db: Path, ledger: Path) -> None:
    """An error event with a number JSON cannot hold (1e400) after the message had
    started: the response cannot be kept, the tokens reported before it still go on
    the ledger, and the job fails as provider_error."""
    reply = Reply(
        "stream",
        message([text_block(good_text(1))], input_tokens=900),
        events_before_stall=1,
        error_data='{"type": "error", "error": {"type": "api_error", "message": "x"}, "n": 1e400}',
    )
    script = Script(reply)
    config, extractor = mock_setup(script)
    document = new_document(shade=12)
    run_jobs(extractor, config)
    job = only_job(document)
    assert job.failure_kind == FailureKind.PROVIDER_ERROR.value
    assert "could not be kept" in job.failure_detail
    assert job.raw_response_path is None
    (row,) = ledger_rows(ledger)
    assert row["input_tokens"] == 900


def test_replay_and_fake_need_no_ledger(app_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mda.extract.fake import FakeExtractor

    monkeypatch.delenv(cost.LEDGER_ENV, raising=False)
    document = new_document(shade=8)
    run_jobs(FakeExtractor(), parse_config({"extractor": "fake"}))
    assert only_job(document).failure_kind is None


# --- the job's provider fields and raw files -------------------------------------------


def test_a_success_records_host_model_request_and_tokens(app_db: Path, ledger: Path) -> None:
    script = Script(success_reply(good_text(1), request_id="req_seen"))
    config, extractor = mock_setup(script)
    document = new_document(shade=9)
    run_jobs(extractor, config)
    job = only_job(document)
    assert (job.provider_host, job.model_id, job.request_id) == (
        "api.anthropic.com",
        MODEL,
        "req_seen",
    )
    assert job.usage == {
        "input_tokens": 7797,
        "output_tokens": 2360,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "thinking_tokens": 0,
    }
    assert job.config_id == config.config_id


def test_a_re_read_sends_the_chosen_kind(app_db: Path, ledger: Path) -> None:
    """Plan 4 and 5.9: the kind a person chose before a re-read reaches the request
    as its fixed sentence (the first read, with no choice, has none)."""
    script = Script(success_reply(good_text(1)))
    config, extractor = mock_setup(script)
    document = new_document(shade=13)
    run_jobs(extractor, config)
    reread(document.pk, actor="tester", doc_type=DocType.PURCHASE_ORDER)
    run_jobs(extractor, config)
    first, second = script.requests
    prompt = load_prompt("v1")
    assert first.body["system"] == prompt
    assert second.body["system"] == prompt + HINT_SEPARATOR + HINT_SENTENCES[DocType.PURCHASE_ORDER]
    assert first.images() == second.images()


def run_batch(
    tmp_path: Path, docs: dict[str, int], config: AppConfig, extractor: Extractor
) -> tuple[Path, dict[str, list[bytes]]]:
    batch = tmp_path / "batch"
    pages = make_batch(batch, docs)
    out = tmp_path / "out"
    run_extract_batch(batch, config, out, extractor, "e" * 40)
    check_run(out, pages, config.content)
    return out, pages


def raws_by_doc(out: Path) -> dict[str, RawResponses]:
    return {r.doc: r for r in load_raw_responses(out)}


def test_extract_batch_writes_every_call_to_the_raw_file(
    app_db: Path, ledger: Path, tmp_path: Path
) -> None:
    script = Script(success_reply(good_text(1)), queue=[Reply("close")])
    config, extractor = mock_setup(script)
    out, _pages = run_batch(tmp_path, {"one_doc": 1}, config, extractor)
    raw = raws_by_doc(out)["one_doc"]
    assert [a.outcome for a in raw.attempts] == ["provider_error", "success"]
    body = raw.attempts[1].body
    assert isinstance(body, dict)
    assert body["type"] == "message"
    assert raw.attempts[0].body is None


def test_a_taken_answer_that_fails_the_checks_is_malformed_in_the_raw_file(
    app_db: Path, ledger: Path, tmp_path: Path
) -> None:
    """The provider layer took the answer (its envelope says success), the shared
    checks refused the text: raw-<doc>.json gives that call the job's kind, as the
    contract's RawAttempt asks, and agrees with doc-<doc>.json."""
    script = Script(success_reply('{"not": "the shape"}'))
    config, extractor = mock_setup(script)
    out, _pages = run_batch(tmp_path, {"shape_doc": 1}, config, extractor)
    (doc,) = load_run_dir(out).docs
    assert doc.failure is not None
    assert doc.failure.kind is FailureKind.MALFORMED
    (attempt,) = raws_by_doc(out)["shape_doc"].attempts
    assert attempt.outcome is FailureKind.MALFORMED
    body = attempt.body
    assert isinstance(body, dict)
    assert body["stop_reason"] == "end_turn"


def test_extract_batch_raw_files_for_failures_and_the_cap(
    app_db: Path, ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Documents run in id order: a 400 (no tokens), a refusal (0.031 USD), then the
    cap of 0.01 USD is reached and the third is not called."""
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"a_bad": 1, "b_refused": 1, "c_cap": 1})
    refused = Reply("stream", message([text_block("{}")], stop_reason="refusal", output_tokens=3))
    bad = Reply("error", error_body("invalid_request_error", "no"), status=400)
    replies = {
        page_list_sha256(pages["a_bad"]): bad,
        page_list_sha256(pages["b_refused"]): refused,
    }
    script = Script(success_reply(good_text(1)), by_pages=replies)
    monkeypatch.setattr(cost, "COST_CAP_USD", Fraction(1, 100))
    config, extractor = mock_setup(script)
    out = tmp_path / "out"
    run_extract_batch(batch, config, out, extractor, "e" * 40)
    run = check_run(out, pages, config.content)
    kinds = {d.doc: (d.failure.kind if d.failure else None) for d in run.docs}
    assert kinds == {
        "a_bad": FailureKind.PROVIDER_ERROR,
        "b_refused": FailureKind.REFUSAL,
        "c_cap": FailureKind.PROVIDER_ERROR,
    }
    assert len(script.requests) == 2
    raws = raws_by_doc(out)
    assert [a.outcome for a in raws["a_bad"].attempts] == ["provider_error"]
    assert raws["a_bad"].attempts[0].body == bad.body
    assert [a.outcome for a in raws["b_refused"].attempts] == ["refusal"]
    assert raws["c_cap"].attempts == []


def test_the_image_knob_changes_the_request_not_the_stored_pages(
    app_db: Path, ledger: Path, tmp_path: Path
) -> None:
    script = Script(success_reply(good_text(1)))
    config = parse_config(external_content(MOCK_URL, max_long_edge=1624))
    extractor = make_extractor(MOCK_URL, transport=mock_transport(script))
    batch = tmp_path / "batch"
    (batch / "big_page").mkdir(parents=True)
    page = png((1624, 2296), 3)
    (batch / "big_page" / "p1.png").write_bytes(page)
    out = tmp_path / "out"
    run_extract_batch(batch, config, out, extractor, "e" * 40)
    run = load_run_dir(out)
    # run.json and the stored page keep the received bytes' hash (the replay key's input).
    assert [h.sha256 for h in run.run.pages] == [sha256_hex(page)]
    assert [p.sha256 for p in Page.objects.all()] == [sha256_hex(page)]
    (sent,) = script.requests[0].images()
    assert sent != page
    assert sha256_hex(sent) not in {h.sha256 for h in run.run.pages}


def test_t_ext_1_no_identity_text_reaches_the_request(
    app_db: Path, ledger: Path, tmp_path: Path
) -> None:
    """T-EXT 1 (문서 밖의 글이 없다): the batch's document IDs, page file names and
    folder names appear nowhere in the requests (underscores are not base64)."""
    script = Script(success_reply(good_text(2)), queue=[success_reply(good_text(1))])
    config, extractor = mock_setup(script)
    run_batch(tmp_path, {"docident_alpha": 1, "docident_beta": 2}, config, extractor)
    assert len(script.requests) == 2
    for sent in script.requests:
        text = json.dumps(sent.body) + json.dumps(sent.headers)
        for word in ("docident_", "p1.png", "p2.png", "batch", str(tmp_path)):
            assert word not in text


# --- the key ---------------------------------------------------------------------------


SCENARIOS = {
    "k_success": success_reply(good_text(1)),
    "k_refusal": Reply(
        "stream", message([text_block(good_text(1))], stop_reason="refusal", output_tokens=5)
    ),
    "k_truncated": Reply(
        "stream", message([text_block("{")], stop_reason="max_tokens", output_tokens=16000)
    ),
    "k_provider": Reply(
        "error", error_body("authentication_error", "invalid x-api-key"), status=401
    ),
    "k_timeout": Reply("sleep", stall=10.0),
}


def test_the_key_is_nowhere_after_a_run(
    app_db: Path, ledger: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """키가 남지 않는다: after an extract-batch run with a recognisable fake key
    (success, refusal, truncated, provider error and timeout), no file under the
    test folder (output folder, data folder with the database, ledger), no column
    of any row, no output line and no failure text holds the key."""
    batch = tmp_path / "batch"
    pages = make_batch(batch, dict.fromkeys(SCENARIOS, 1))
    by_pages = {page_list_sha256(pages[name]): reply for name, reply in SCENARIOS.items()}
    script = Script(success_reply(good_text(1)), by_pages=by_pages)
    with FakeProvider(script) as provider:
        config = parse_config(external_content(provider.base_url))
        extractor = make_extractor(provider.base_url, call_limit=1, total_limit=1.5)
        out = tmp_path / "out"
        run_extract_batch(batch, config, out, extractor, "e" * 40)
    run = check_run(out, pages, config.content)
    kinds = {d.doc: (d.failure.kind if d.failure else None) for d in run.docs}
    assert kinds == {
        "k_success": None,
        "k_refusal": FailureKind.REFUSAL,
        "k_truncated": FailureKind.TRUNCATED,
        "k_provider": FailureKind.PROVIDER_ERROR,
        "k_timeout": FailureKind.TIMEOUT,
    }
    # Every request did carry the key (so its absence below means something).
    assert all(r.headers["authorization"] == f"Bearer {FAKE_KEY}" for r in script.requests)
    assert find_key(tmp_path) == []
    # Every column of every row of every table of the application (the file scan above
    # also read the database file and its write-ahead log byte for byte). The models are
    # taken from the application, so a table added later is scanned too.
    models = list(apps.get_app_config("mda").get_models())
    names = {m.__name__ for m in models}
    assert names >= {
        "Document",
        "Page",
        "Job",
        "Extraction",
        "FieldEdit",
        "Choice",
        "ConfirmedQty",
        "Event",
        "EventText",
        "Allocation",
        "DecisionSnapshot",
    }
    with CaptureQueriesContext(connection) as scanned:
        rows = [row for model in models for row in QuerySet(model).values()]
    assert len(rows) > 0
    # Every table of the application was read, the empty ones (here the master data
    # tables) included: a scan narrowed to some tables fails here. The tables expected are
    # taken from the database file itself (SQLite's schema, not the model registry the scan
    # walks), so a table the registry missed would be missed by the scan and found here.
    in_database = {
        table for table in connection.introspection.table_names() if table.startswith("mda_")
    }
    read = {
        table
        for table in in_database
        for query in scanned.captured_queries
        if query["sql"].startswith("SELECT") and f'FROM "{table}"' in query["sql"]
    }
    assert read == in_database
    assert {QuerySet(model).query.get_meta().db_table for model in models} == in_database
    assert {
        "mda_partner",
        "mda_purchaseorderline",
        "mda_masterversion",
        "mda_allocation",
        "mda_decisionsnapshot",
    } <= in_database
    assert FAKE_KEY not in json.dumps(rows, default=str)
    captured = capfd.readouterr()
    assert FAKE_KEY not in captured.out
    assert FAKE_KEY not in captured.err
    for job in Job.objects.all():
        assert FAKE_KEY not in job.failure_detail
