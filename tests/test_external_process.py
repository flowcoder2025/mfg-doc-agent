"""The external extractor through the ``mda`` command, as separate processes, against
a fake provider on the loopback address (``tests/fake_anthropic.py``).

* the cost ledger's total adds up across processes, and a later process at the
  cap does not call (K51, T-EXT 4: each ``extract-batch`` makes a new database,
  so only a ledger outside it can carry the total);
* without the key or a usable ledger nothing is called or written (exit 2);
* the key is in no output, file or log line, even with the SDK's debug log on;
* replay records built from an external run replay to the same results.
"""

import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from mdcontract.enums import FailureKind
from mdcontract.layout import load_raw_responses, load_run_dir
from pydantic import JsonValue

from mda import cost, jobs
from mda.batch import run_extract_batch
from mda.config import parse_config
from mda.digest import page_list_sha256
from mda.extract.replay import RecordedOutcome, ReplayRecord
from mda.replay_build import main as replay_build_main
from tests.external_support import FAKE_KEY, external_content, find_key, good_text, make_extractor
from tests.fake_anthropic import (
    FakeProvider,
    Reply,
    Script,
    error_body,
    message,
    mock_transport,
    success_reply,
    text_block,
    thinking_block,
)
from tests.test_extract_batch import check_run, clean_env, make_batch

MDA = Path(sys.executable).parent / "mda"
REPO_ROOT = Path(__file__).resolve().parent.parent
EXIT_USAGE = 2
ONE_CALL_USD = Fraction(78388, 1_000_000)


def run_mda(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(MDA), *args], env=env, capture_output=True, text=True, timeout=180, check=False
    )


def write_config(path: Path, content: dict[str, JsonValue]) -> Path:
    path.write_text(json.dumps(content, indent=1), encoding="utf-8")
    return path


def external_env(tmp_path: Path, ledger: Path) -> dict[str, str]:
    """The environment of an external run; the ledger file is made when missing
    (the app never makes it)."""
    if not ledger.exists():
        ledger.write_bytes(b"")
    env = clean_env(tmp_path)
    env["ANTHROPIC_API_KEY"] = FAKE_KEY
    env[cost.LEDGER_ENV] = str(ledger)
    return env


def ledger_lines(path: Path) -> list[dict[str, JsonValue]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert all(isinstance(row, dict) for row in rows)
    return rows


def test_the_ledger_total_carries_across_processes_and_stops_the_third(tmp_path: Path) -> None:
    """Two separate ``mda extract-batch`` processes each add one line; their sum
    reaches the 150 USD cap, and a third process records "cost cap" without
    calling. A hand-written first line (like WI-002's) counts too."""
    ledger = tmp_path / "ledger.jsonl"
    # 150 - 0.1 leaves room for exactly two calls of 0.078388 USD before the cap.
    ledger.write_text(
        '{"ts": "2026-11-22T16:45:00Z", "source": "earlier spend", "usd": "149.9"}\n',
        encoding="utf-8",
    )
    batch = tmp_path / "batch"
    make_batch(batch, {"one_doc": 1})
    script = Script(success_reply(good_text(1)))
    with FakeProvider(script) as provider:
        config = write_config(tmp_path / "config.json", external_content(provider.base_url))
        env = external_env(tmp_path, ledger)
        results = []
        for number in (1, 2, 3):
            out = tmp_path / f"out{number}"
            done = run_mda(
                ["extract-batch", str(batch), "--config", str(config), "--out", str(out)], env
            )
            assert done.returncode == 0, done.stderr
            results.append((done, load_run_dir(out)))
            assert len(script.requests) == min(number, 2)
    assert cost.CostLedger(ledger).total() == Fraction("149.9") + 2 * ONE_CALL_USD
    rows = ledger_lines(ledger)
    assert len(rows) == 3
    assert [row["usd"] for row in rows[1:]] == ["0.078388", "0.078388"]
    first, second, third = results
    assert first[1].docs[0].failure is None
    assert second[1].docs[0].failure is None
    failure = third[1].docs[0].failure
    assert failure is not None
    assert failure.kind is FailureKind.PROVIDER_ERROR
    assert failure.detail.startswith("cost cap")
    # Each process over 80 % says so once on standard error.
    for done, _run in results:
        notices = [line for line in done.stderr.splitlines() if "cost notice" in line]
        assert len(notices) == 1, done.stderr


@pytest.mark.parametrize(
    "problem",
    [
        "no key",
        "empty key",
        "no ledger",
        "relative ledger",
        "no folder",
        "no file",
        "bad ledger",
        "headers",
        "log",
    ],
)
def test_without_key_or_ledger_nothing_is_called_or_written(tmp_path: Path, problem: str) -> None:
    ledger = tmp_path / "ledger.jsonl"
    batch = tmp_path / "batch"
    make_batch(batch, {"one_doc": 1})
    script = Script(success_reply(good_text(1)))
    with FakeProvider(script) as provider:
        config = write_config(tmp_path / "config.json", external_content(provider.base_url))
        env = external_env(tmp_path, ledger)
        match problem:
            case "no key":
                del env["ANTHROPIC_API_KEY"]
            case "empty key":
                env["ANTHROPIC_API_KEY"] = ""
            case "no ledger":
                del env[cost.LEDGER_ENV]
            case "relative ledger":
                env[cost.LEDGER_ENV] = "ledger.jsonl"
            case "no folder":
                env[cost.LEDGER_ENV] = str(tmp_path / "missing" / "ledger.jsonl")
            case "bad ledger":
                ledger.write_text("not json\n", encoding="utf-8")
            case "no file":
                ledger.unlink()
            case "headers":
                env["ANTHROPIC_CUSTOM_HEADERS"] = "anthropic-beta: x"
            case "log":
                env["ANTHROPIC_LOG"] = "debug"
        out = tmp_path / "out"
        done = run_mda(
            ["extract-batch", str(batch), "--config", str(config), "--out", str(out)], env
        )
    assert done.returncode == EXIT_USAGE
    assert "nothing called or written" in done.stderr
    assert not out.exists()
    assert script.requests == []
    assert FAKE_KEY not in done.stderr + done.stdout
    if problem == "no file":
        assert not ledger.exists()  # K51: never created


def test_the_key_is_in_no_output_file_or_log(tmp_path: Path) -> None:
    """키가 남지 않는다, as a process: success, refusal, truncated, an error answer
    and a broken connection (tried twice), against a provider that echoes the
    request's authorization header back in a response header and in its error
    body, with other credential variables set. stdout, stderr, the output folder,
    the ledger and the temporary folder hold no key. (Timeouts, and the database
    and data folder, which the command removes, are checked in process:
    tests/test_external_jobs.py; ANTHROPIC_LOG refuses the run:
    test_the_sdk_log_variable_refuses_the_run.)"""
    ledger = tmp_path / "ledger.jsonl"
    batch = tmp_path / "batch"
    scenarios = {
        "k_success": Reply(
            "stream", message([thinking_block(), text_block(good_text(1))]), echo_auth=True
        ),
        "k_refusal": Reply(
            "stream",
            message([text_block(good_text(1))], stop_reason="refusal", output_tokens=5),
            echo_auth=True,
        ),
        "k_truncated": Reply(
            "stream",
            message([text_block("{")], stop_reason="max_tokens", output_tokens=16000),
            echo_auth=True,
        ),
        "k_provider": Reply(
            "error",
            error_body("authentication_error", "invalid x-api-key"),
            status=401,
            echo_auth=True,
        ),
        "k_broken": Reply("close"),
    }
    pages = make_batch(batch, dict.fromkeys(scenarios, 1))
    by_pages = {page_list_sha256(pages[name]): reply for name, reply in scenarios.items()}
    script = Script(success_reply(good_text(1)), by_pages=by_pages)
    with FakeProvider(script) as provider:
        content = external_content(provider.base_url)
        config = write_config(tmp_path / "config.json", content)
        env = external_env(tmp_path, ledger) | {
            "ANTHROPIC_AUTH_TOKEN": "another-credential",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
        }
        out = tmp_path / "out"
        done = run_mda(
            ["extract-batch", str(batch), "--config", str(config), "--out", str(out)], env
        )
    assert done.returncode == 0, done.stderr
    run = check_run(out, pages, content)
    kinds = {d.doc: (d.failure.kind if d.failure else None) for d in run.docs}
    assert kinds == {
        "k_success": None,
        "k_refusal": FailureKind.REFUSAL,
        "k_truncated": FailureKind.TRUNCATED,
        "k_provider": FailureKind.PROVIDER_ERROR,
        "k_broken": FailureKind.PROVIDER_ERROR,
    }
    assert len(script.requests) == 6  # the broken connection was tried twice
    assert all(r.headers["authorization"] == f"Bearer {FAKE_KEY}" for r in script.requests)
    assert FAKE_KEY not in done.stdout
    assert FAKE_KEY not in done.stderr
    assert "another-credential" not in json.dumps([r.headers for r in script.requests])
    assert find_key(tmp_path) == []
    assert list((tmp_path / "tmpdir").iterdir()) == []


def test_the_sdk_log_variable_refuses_the_run(tmp_path: Path) -> None:
    """ANTHROPIC_LOG=debug would have the SDK and the HTTP client print requests and
    response headers (here, ones that echo the key) to standard error: the run is
    refused at the start, nothing is called and no key is printed."""
    ledger = tmp_path / "ledger.jsonl"
    batch = tmp_path / "batch"
    make_batch(batch, {"one_doc": 1})
    script = Script(Reply("stream", message([text_block(good_text(1))]), echo_auth=True))
    with FakeProvider(script) as provider:
        config = write_config(tmp_path / "config.json", external_content(provider.base_url))
        env = external_env(tmp_path, ledger) | {"ANTHROPIC_LOG": "debug"}
        out = tmp_path / "out"
        done = run_mda(
            ["extract-batch", str(batch), "--config", str(config), "--out", str(out)], env
        )
    assert done.returncode == EXIT_USAGE
    assert "ANTHROPIC_LOG" in done.stderr
    assert script.requests == []
    assert FAKE_KEY not in done.stderr + done.stdout
    assert not out.exists()


# --- replay records from an external run -------------------------------------------------


def test_records_from_an_external_run_replay_to_the_same_results(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv(cost.LEDGER_ENV, str(ledger))
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"r_two": 2, "r_thinking": 1, "r_cut": 1, "r_bad": 1, "r_shape": 1})
    replies = {
        "r_two": success_reply(good_text(2)),
        "r_thinking": Reply("stream", message([thinking_block("x"), text_block(good_text(1))])),
        "r_cut": Reply("stream", message([text_block(good_text(1))], stop_reason="max_tokens")),
        "r_bad": Reply("error", error_body("invalid_request_error", "too big"), status=400),
        "r_shape": success_reply('{"schema_version": "1"}'),
    }
    script = Script(
        success_reply(good_text(1)),
        by_pages={page_list_sha256(pages[n]): r for n, r in replies.items()},
    )
    content = external_content("https://api.anthropic.com")
    config = parse_config(content)
    extractor = make_extractor("https://api.anthropic.com", transport=mock_transport(script))
    external_out = tmp_path / "external"
    run_extract_batch(batch, config, external_out, extractor, "e" * 40)
    external = {d.doc: d for d in load_run_dir(external_out).docs}

    store = tmp_path / "store"
    assert replay_build_main([str(batch), str(external_out), "--store", str(store)]) == 0
    records = [ReplayRecord.model_validate_json(p.read_bytes()) for p in sorted(store.iterdir())]
    assert len(records) == 5
    by_key = {r.key: r for r in records}
    for name in replies:
        record = by_key[page_list_sha256(pages[name])]
        assert record.provider_meta is not None
        assert record.provider_meta.provider_host == "api.anthropic.com"
    assert by_key[page_list_sha256(pages["r_cut"])].outcome is RecordedOutcome.TRUNCATED
    assert by_key[page_list_sha256(pages["r_bad"])].outcome is RecordedOutcome.PROVIDER_ERROR
    # The provider layer took this answer; the shared checks refuse it on replay too.
    assert by_key[page_list_sha256(pages["r_shape"])].outcome is RecordedOutcome.SUCCESS

    # Existing records are kept unless asked.
    assert replay_build_main([str(batch), str(external_out), "--store", str(store)]) == 1
    assert (
        replay_build_main([str(batch), str(external_out), "--store", str(store), "--replace"]) == 0
    )

    replay_config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    from mda.config import build_extractor

    replay_out = tmp_path / "replayed"
    run_extract_batch(batch, replay_config, replay_out, build_extractor(replay_config), "e" * 40)
    replayed = {d.doc: d for d in load_run_dir(replay_out).docs}
    for name in replies:
        assert replayed[name].extraction == external[name].extraction, name
        before, after = external[name].failure, replayed[name].failure
        assert (before is None) == (after is None), name
        if before is not None and after is not None:
            assert after.kind is before.kind, name
            assert after.detail == before.detail, name
    assert {r.doc for r in load_raw_responses(replay_out)} == set(replies)


def test_a_document_whose_cost_was_not_recorded_is_recorded_by_its_message(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider answered completely, but the ledger line could not be written,
    so the run failed the document as provider_error; the raw file keeps the call's
    success. The record is built from the provider layer's reading of the message:
    success, which replays as the extraction it was."""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv(cost.LEDGER_ENV, str(ledger))
    monkeypatch.setattr(jobs, "LEDGER_WRITE_FAILURES", [])

    def refuse(self: cost.CostLedger, entry: object) -> Fraction:
        raise cost.LedgerError("disk full")

    monkeypatch.setattr(cost.CostLedger, "append", refuse)
    batch = tmp_path / "batch"
    make_batch(batch, {"lost_cost": 1})
    script = Script(success_reply(good_text(1)))
    config = parse_config(external_content("https://api.anthropic.com"))
    extractor = make_extractor("https://api.anthropic.com", transport=mock_transport(script))
    out = tmp_path / "external"
    run_extract_batch(batch, config, out, extractor, "e" * 40)
    (doc,) = load_run_dir(out).docs
    assert doc.failure is not None
    assert doc.failure.kind is FailureKind.PROVIDER_ERROR
    (raw,) = load_raw_responses(out)
    assert raw.attempts[-1].outcome == "success"
    store = tmp_path / "store"
    assert replay_build_main([str(batch), str(out), "--store", str(store)]) == 0
    (path,) = store.iterdir()
    record = ReplayRecord.model_validate_json(path.read_bytes())
    assert record.outcome is RecordedOutcome.SUCCESS
    assert record.detail is None
    replay_config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    from mda.config import build_extractor

    replay_out = tmp_path / "replayed"
    run_extract_batch(batch, replay_config, replay_out, build_extractor(replay_config), "e" * 40)
    (replayed,) = load_run_dir(replay_out).docs
    assert replayed.failure is None
    assert replayed.extraction is not None


@pytest.mark.parametrize("problem", ["no key", "no ledger file"])
def test_the_worker_without_key_or_ledger_ends_with_one_line(tmp_path: Path, problem: str) -> None:
    """``manage.py worker`` with the external extractor and no key or no ledger
    file: one line on standard error, a non-zero exit, no traceback, no call."""
    ledger = tmp_path / "ledger.jsonl"
    data = tmp_path / "data"
    data.mkdir()
    script = Script(success_reply(good_text(1)))
    with FakeProvider(script) as provider:
        config = write_config(tmp_path / "config.json", external_content(provider.base_url))
        env = external_env(tmp_path, ledger) | {
            "MDA_DATA_DIR": str(data),
            "MDA_SECRET_KEY": "worker-test-key-not-a-secret",
            "DJANGO_SETTINGS_MODULE": "mda.settings",
        }
        if problem == "no key":
            del env["ANTHROPIC_API_KEY"]
        else:
            ledger.unlink()
        done = subprocess.run(
            [sys.executable, "manage.py", "worker", "--config", str(config), "--once"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    lines = [line for line in done.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, done.stderr
    assert "not started" in lines[0]
    assert script.requests == []
    assert FAKE_KEY not in done.stderr + done.stdout


def test_a_stream_cut_before_message_stop_is_not_recorded_as_a_success(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R1: the stream ended after a complete message_delta (end_turn, a valid JSON
    text) but without message_stop. The run failed it as provider_error, and the
    record keeps that failure: it never replays as a success."""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv(cost.LEDGER_ENV, str(ledger))
    batch = tmp_path / "batch"
    make_batch(batch, {"cut_stream": 1})
    body = message([text_block(good_text(1))])
    script = Script(Reply("stream", body, events_before_stall=5))
    config = parse_config(external_content("https://api.anthropic.com"))
    extractor = make_extractor("https://api.anthropic.com", transport=mock_transport(script))
    out = tmp_path / "external"
    run_extract_batch(batch, config, out, extractor, "e" * 40)
    (doc,) = load_run_dir(out).docs
    assert doc.failure is not None
    assert doc.failure.kind is FailureKind.PROVIDER_ERROR
    (raw,) = load_raw_responses(out)
    last = raw.attempts[-1]
    assert last.outcome is FailureKind.PROVIDER_ERROR
    assert isinstance(last.body, dict)
    assert last.body["stop_reason"] == "end_turn"  # complete-looking, yet cut
    store = tmp_path / "store"
    assert replay_build_main([str(batch), str(out), "--store", str(store)]) == 0
    (path,) = store.iterdir()
    record = ReplayRecord.model_validate_json(path.read_bytes())
    assert record.outcome is RecordedOutcome.PROVIDER_ERROR
    replay_config = parse_config({"extractor": "replay", "replay_dir": str(store)})
    from mda.config import build_extractor

    replay_out = tmp_path / "replayed"
    run_extract_batch(batch, replay_config, replay_out, build_extractor(replay_config), "e" * 40)
    (replayed,) = load_run_dir(replay_out).docs
    assert replayed.failure is not None
    assert replayed.failure.kind is FailureKind.PROVIDER_ERROR
