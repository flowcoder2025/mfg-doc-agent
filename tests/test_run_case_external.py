"""``mda run-case`` with the extractors of WI-008, as a process (``docs/RUN_CASE.md``):
the environment check before anything runs when a document is to be read by the external
extractor, and the raw response files (``raw-<doc_id>.json``) of the documents an
extractor read, but not of documents given with ``--oracle``.

The external extractor talks to the fake provider on the loopback address
(``tests/fake_anthropic.py``); the cost ledger is a file in pytest's temporary folder.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

import pytest
from mdcontract.enums import DocStatus, DocType, FailureKind, OracleMode
from mdcontract.layout import load_raw_responses, load_run_dir
from pydantic import JsonValue

from mda import cli, cost
from mda.config import parse_config
from mda.digest import page_list_sha256
from mda.extract.fake import model_text
from mda.extract.replay import RecordedOutcome, make_record, write_record
from mda.run_case import given_read_config
from tests.external_support import FAKE_KEY, external_content, good_text
from tests.fake_anthropic import FakeProvider, Reply, Script, message, success_reply, text_block
from tests.test_run_case import app_world_case, clean_env

MDA = Path(sys.executable).parent / "mda"
EXIT_USAGE = 2
FIRST, LAST = "w3k8p", "r5t2v"
"""The two documents of ``app_world_case``, in process order (the same page bytes)."""


def run_mda(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(MDA), "run-case", *args], env=env, capture_output=True, text=True, timeout=180
    )


def config_file(path: Path, content: dict[str, JsonValue]) -> Path:
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def mode_args(mode: OracleMode, oracle_dir: Path) -> list[str]:
    match mode:
        case OracleMode.NONE:
            return []
        case OracleMode.ALL:
            return ["--oracle", str(oracle_dir)]
        case OracleMode.BEFORE_LAST:
            return ["--oracle", str(oracle_dir), "--oracle-before-last"]
        case _:
            raise AssertionError(mode)


def external_env(tmp_path: Path) -> dict[str, str]:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    env = clean_env(tmp_path)
    env["ANTHROPIC_API_KEY"] = FAKE_KEY
    env[cost.LEDGER_ENV] = str(ledger)
    return env


@pytest.mark.parametrize("mode", [OracleMode.NONE, OracleMode.BEFORE_LAST])
@pytest.mark.parametrize("problem", ["no key", "no ledger", "no ledger file", "headers"])
def test_external_without_key_or_ledger_calls_and_writes_nothing(
    tmp_path: Path, mode: OracleMode, problem: str
) -> None:
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    script = Script(success_reply(good_text(1)))
    with FakeProvider(script) as provider:
        config = config_file(tmp_path / "config.json", external_content(provider.base_url))
        env = external_env(tmp_path)
        match problem:
            case "no key":
                del env["ANTHROPIC_API_KEY"]
            case "no ledger":
                del env[cost.LEDGER_ENV]
            case "no ledger file":
                (tmp_path / "ledger.jsonl").unlink()
            case "headers":
                env["ANTHROPIC_CUSTOM_HEADERS"] = "anthropic-beta: x"
        out = tmp_path / "out"
        args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
        done = run_mda([*args, *mode_args(mode, oracle_dir)], env)
    assert done.returncode == EXIT_USAGE, done.stderr
    assert "nothing called or written" in done.stderr
    assert not out.exists()
    assert script.requests == []
    assert list((tmp_path / "tmpdir").iterdir()) == []  # no temporary database was made
    assert FAKE_KEY not in done.stderr + done.stdout


AT_CAP = '{"ts": "2026-11-22T16:45:00Z", "source": "earlier spend", "usd": "150"}\n'
"""A ledger whose total is the 150 USD cap: the job layer calls no model any more."""


@pytest.mark.parametrize("environment", ["no variables", "a ledger at the cap"])
def test_external_with_every_document_given_needs_no_key(tmp_path: Path, environment: str) -> None:
    # --oracle alone: no document is read by a model, so neither variable is needed, the
    # given reads do not go through the cost gate, and the ledger is not touched.
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    script = Script(success_reply(good_text(1)))
    env = clean_env(tmp_path)
    ledger = tmp_path / "ledger.jsonl"
    if environment == "a ledger at the cap":
        env = external_env(tmp_path)
        ledger.write_text(AT_CAP, encoding="utf-8")
    with FakeProvider(script) as provider:
        config = config_file(tmp_path / "config.json", external_content(provider.base_url))
        out = tmp_path / "out"
        args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
        done = run_mda([*args, *mode_args(OracleMode.ALL, oracle_dir)], env)
    assert done.returncode == 0, done.stderr
    assert script.requests == []
    run = load_run_dir(out)
    assert [s.status for s in run.steps] == [DocStatus.REVIEW] * 3
    assert all(s.failure is None and s.reconcile is not None for s in run.steps)
    processed, confirmed, _copy = run.steps
    assert processed.reconcile is not None
    assert confirmed.reconcile is not None
    # The confirm_qty step was written (its input changed).
    assert confirmed.reconcile.input_hashes.confirmed != processed.reconcile.input_hashes.confirmed
    assert load_raw_responses(out) == []
    assert sorted(p.name for p in out.iterdir() if p.name.startswith("raw-")) == []
    if environment == "a ledger at the cap":
        assert ledger.read_text(encoding="utf-8") == AT_CAP
    else:
        assert not ledger.exists()


def test_a_ledger_at_the_cap_stops_only_the_model_read(tmp_path: Path) -> None:
    # --oracle-before-last with a ledger at the cap: the given first document is read
    # (review), the last one, which a model would read, fails with "cost cap" uncalled.
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    script = Script(success_reply(good_text(1)))
    env = external_env(tmp_path)
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(AT_CAP, encoding="utf-8")
    with FakeProvider(script) as provider:
        config = config_file(tmp_path / "config.json", external_content(provider.base_url))
        out = tmp_path / "out"
        args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
        done = run_mda([*args, *mode_args(OracleMode.BEFORE_LAST, oracle_dir)], env)
    assert done.returncode == 0, done.stderr
    assert script.requests == []
    run = load_run_dir(out)
    assert [s.status for s in run.steps] == [
        DocStatus.REVIEW,
        DocStatus.REVIEW,
        DocStatus.READ_FAILED,
    ]
    failure = run.steps[2].failure
    assert failure is not None
    assert failure.kind is FailureKind.PROVIDER_ERROR
    assert failure.detail.startswith("cost cap")
    assert ledger.read_text(encoding="utf-8") == AT_CAP
    (raw,) = load_raw_responses(out)
    assert (raw.doc, raw.attempts) == (LAST, [])  # no call, no attempt


def test_the_given_read_configuration_keeps_the_run_configuration() -> None:
    external = parse_config(external_content("http://127.0.0.1:9"))
    view = given_read_config(external)
    assert external.billable
    assert not view.billable
    assert (view.content, view.config_id, view.max_long_edge) == (
        external.content,
        external.config_id,
        external.max_long_edge,
    )
    fake = parse_config({"extractor": "fake"})
    assert given_read_config(fake) is fake


@pytest.mark.parametrize("mode", [OracleMode.NONE, OracleMode.BEFORE_LAST])
@pytest.mark.parametrize("problem", ["no key", "no ledger"])
def test_the_environment_is_checked_before_any_temporary_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: OracleMode, problem: str
) -> None:
    # In process: making the temporary folder or setting up its database fails the test
    # at once, so the refusal must come before both.
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    monkeypatch.setenv(cost.LEDGER_ENV, str(ledger))
    monkeypatch.delenv("ANTHROPIC_API_KEY" if problem == "no key" else cost.LEDGER_ENV)

    def too_late(*_args: object) -> NoReturn:
        raise AssertionError("a temporary folder or database was made before the check")

    monkeypatch.setattr(cli, "_temporary_folder", too_late)
    monkeypatch.setattr(cli, "_setup_django", too_late)
    config = config_file(tmp_path / "config.json", external_content("http://127.0.0.1:9"))
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
    assert cli.main(["run-case", *args, *mode_args(mode, oracle_dir)]) == EXIT_USAGE
    assert not out.exists()


@pytest.mark.parametrize("mode", [OracleMode.NONE, OracleMode.BEFORE_LAST])
def test_external_reads_write_raw_response_files(tmp_path: Path, mode: OracleMode) -> None:
    # Each document's page gets its own answer; every attempt of a raw response file holds
    # exactly that document's answer, nothing of the request.
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case", distinct_pages=True)
    replies: dict[str, Reply] = {}
    for doc in (FIRST, LAST):
        body = message([text_block(model_text(DocType.DELIVERY_NOTE, 1, doc))])
        body["id"] = f"msg_{doc}"
        replies[doc] = Reply("stream", body, request_id=f"req_{doc}")
    by_pages = {
        page_list_sha256([(folder / "docs" / doc / "p1.png").read_bytes()]): reply
        for doc, reply in replies.items()
    }
    script = Script(Reply("error", {"type": "error"}, status=500), by_pages=by_pages)
    with FakeProvider(script) as provider:
        config = config_file(tmp_path / "config.json", external_content(provider.base_url))
        out = tmp_path / "out"
        args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
        done = run_mda([*args, *mode_args(mode, oracle_dir)], external_env(tmp_path))
    assert done.returncode == 0, done.stderr
    read = [FIRST, LAST] if mode is OracleMode.NONE else [LAST]
    assert len(script.requests) == len(read)
    run = load_run_dir(out)
    assert [s.status for s in run.steps] == [DocStatus.REVIEW] * 3
    raws = {raw.doc: raw for raw in load_raw_responses(out)}
    assert sorted(raws) == sorted(read)
    for doc, raw in raws.items():
        (attempt,) = raw.attempts
        assert attempt.outcome == "success"
        assert attempt.body == replies[doc].body
    requests = [json.dumps(r.body) for r in script.requests]
    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        assert FAKE_KEY not in text
        assert not any(request in text for request in requests)


@pytest.mark.parametrize("mode", [OracleMode.NONE, OracleMode.BEFORE_LAST, OracleMode.ALL])
def test_fake_reads_write_raw_response_files(tmp_path: Path, mode: OracleMode) -> None:
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    config = config_file(tmp_path / "config.json", {"extractor": "fake"})
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
    done = run_mda([*args, *mode_args(mode, oracle_dir)], clean_env(tmp_path))
    assert done.returncode == 0, done.stderr
    load_run_dir(out)
    read = {OracleMode.NONE: [FIRST, LAST], OracleMode.BEFORE_LAST: [LAST], OracleMode.ALL: []}
    raws = load_raw_responses(out)
    assert sorted(raw.doc for raw in raws) == sorted(read[mode])
    for raw in raws:
        # The fake extractor's raw response is the model text it made, read as JSON.
        (attempt,) = raw.attempts
        assert attempt.outcome == "success"
        assert isinstance(attempt.body, dict)
        assert attempt.body["doc_type"] == "delivery_note"


def test_replay_reads_write_raw_response_files(tmp_path: Path) -> None:
    folder, _oracle_dir, _initial = app_world_case(tmp_path / "case")
    page = (folder / "docs" / FIRST / "p1.png").read_bytes()
    store = tmp_path / "store"
    stored: JsonValue = {"id": "msg_replay", "content": [{"type": "text", "text": "kept as sent"}]}
    write_record(
        store,
        make_record([page], RecordedOutcome.SUCCESS, good_text(1), stored, {"input": 1}, None),
    )
    config = config_file(
        tmp_path / "config.json", {"extractor": "replay", "replay_dir": str(store)}
    )
    out = tmp_path / "out"
    args = [str(folder), "--level", "scan", "--config", str(config), "--out", str(out)]
    done = run_mda(args, clean_env(tmp_path))
    assert done.returncode == 0, done.stderr
    run = load_run_dir(out)
    assert run.run.oracle is OracleMode.NONE
    raws = {raw.doc: raw for raw in load_raw_responses(out)}
    assert sorted(raws) == sorted([FIRST, LAST])
    for raw in raws.values():
        (attempt,) = raw.attempts
        assert (attempt.outcome, attempt.body) == ("success", stored)
