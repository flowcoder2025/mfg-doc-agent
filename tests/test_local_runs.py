"""The local extractor through the job layer, ``mda extract-batch``, ``mda run-case`` and
``manage.py worker`` with a scripted model: the read statistics (``extract_stats``), a
failed local read that calls nothing outside this machine (T-EXT 3), and configurations
that cannot start."""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from mdcontract.enums import DocStatus, FailureKind
from mdcontract.layout import load_raw_responses, load_run_dir
from mdcontract.run import ExtractStats, RunOutput
from pydantic import JsonValue

from mda import jobs
from mda.batch import RESPONSE_NOT_STORED, read_stats, run_extract_batch
from mda.config import build_extractor, parse_config
from mda.extract.external import ExternalExtractor
from mda.extract.images import SentImage
from mda.extract.local import Generated, LocalExtractor, StopReason, Turn
from mda.extract.provider_anthropic import AnthropicLayer
from mda.extract.replay import RecordedOutcome, make_record, write_record
from mda.jobs import run_worker
from mda.models import Document, Extraction, Job
from tests.external_support import FAKE_KEY, external_content, good_text, make_extractor
from tests.fake_anthropic import Script, mock_transport, success_reply
from tests.local_support import (
    Answer,
    Clock,
    FakeRunner,
    broken,
    good,
    local_content,
    make_local,
    make_snapshot,
)
from tests.test_extract_batch import check_run, clean_env, make_batch
from tests.test_jobs import new_document, run_jobs
from tests.test_run_case import app_world_case

REPO_ROOT = Path(__file__).resolve().parent.parent
MDA = Path(sys.executable).parent / "mda"
LOCAL = parse_config(local_content())
STOP, LENGTH = "stop", "length"
EXIT_USAGE = 2


def stats_of(run: RunOutput) -> dict[str, ExtractStats | None]:
    return {d.doc: d.extract_stats for d in run.docs}


def counts(stats: ExtractStats | None) -> tuple[bool, int]:
    assert stats is not None
    return stats.first_response_ok, stats.calls


# --- extract-batch, in process -----------------------------------------------------------


def test_extract_batch_records_how_each_local_read_went(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, dict.fromkeys(["d1", "d2", "d3", "d4", "d5"], 1))
    runner = FakeRunner(
        [
            Answer(good()),  # d1
            *[Answer(broken()), Answer(broken()), Answer(good())],  # d2
            *[Answer(broken())] * 3,  # d3
            Answer("{", StopReason.LENGTH),  # d4
            Answer(error=RuntimeError("x")),  # d5
        ]
    )
    out = tmp_path / "out"
    written = run_extract_batch(batch, LOCAL, out, make_local(runner), "f" * 40)
    run = check_run(out, pages, local_content())
    assert run.docs == written
    assert {doc: counts(s) for doc, s in stats_of(run).items()} == {
        "d1": (True, 1),
        "d2": (False, 3),
        "d3": (False, 3),
        "d4": (False, 1),
        "d5": (False, 1),
    }
    kinds = {d.doc: None if d.failure is None else d.failure.kind for d in run.docs}
    assert kinds == {
        "d1": None,
        "d2": None,
        "d3": FailureKind.MALFORMED,
        "d4": FailureKind.TRUNCATED,
        "d5": FailureKind.PROVIDER_ERROR,
    }
    assert {r.doc: len(r.attempts) for r in load_raw_responses(out)} == {
        "d1": 1,
        "d2": 3,
        "d3": 3,
        "d4": 1,
        "d5": 1,
    }
    assert runner.loads == 1


def test_a_read_that_only_loaded_has_no_calls(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1, "d2": 1})
    runner = FakeRunner([Answer(good())], load_seconds=901.0)
    out = tmp_path / "out"
    run_extract_batch(batch, LOCAL, out, make_local(runner), "f" * 40)
    run = check_run(out, pages, local_content())
    assert {doc: counts(s) for doc, s in stats_of(run).items()} == {
        "d1": (False, 0),
        "d2": (True, 1),
    }
    assert run.docs[0].failure is not None
    assert run.docs[0].failure.kind is FailureKind.TIMEOUT


def test_an_answer_stopped_by_the_limit_is_one_call(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1, "d2": 1})
    # d1 is stopped while it generates; d2 is complete, but after its limit.
    runner = FakeRunner(
        [Answer("{", StopReason.DEADLINE, 880.0), Answer(good(), seconds=901.0)], load_seconds=30.0
    )
    out = tmp_path / "out"
    run_extract_batch(batch, LOCAL, out, make_local(runner), "f" * 40)
    run = check_run(out, pages, local_content())
    assert {doc: counts(s) for doc, s in stats_of(run).items()} == {
        "d1": (False, 1),
        "d2": (False, 1),
    }
    assert {d.failure.kind for d in run.docs if d.failure} == {FailureKind.TIMEOUT}


def test_no_time_left_after_a_refused_answer(app_db: Path, tmp_path: Path) -> None:
    """The read is a timeout; its one call keeps its own kind (``check_run`` knows this)."""
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1})
    runner = FakeRunner([Answer(broken(), seconds=900.0)], load_seconds=0.0)
    out = tmp_path / "out"
    run_extract_batch(batch, LOCAL, out, make_local(runner), "f" * 40)
    run = check_run(out, pages, local_content())
    assert run.docs[0].failure is not None
    assert run.docs[0].failure.kind is FailureKind.TIMEOUT
    (raw,) = load_raw_responses(out)
    assert [a.outcome for a in raw.attempts] == [FailureKind.MALFORMED]
    assert counts(run.docs[0].extract_stats) == (False, 1)


# --- reads whose number of calls is not known --------------------------------------------


def no_response_files(monkeypatch: pytest.MonkeyPatch) -> None:
    write = jobs.write_atomic

    def refuse(path: Path, data: bytes) -> None:
        if path.parent.name == jobs.RESPONSES_DIR:
            raise OSError("disk full")
        write(path, data)

    monkeypatch.setattr(jobs, "write_atomic", refuse)


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (Answer(good()), FailureKind.INTERRUPTED),
        (Answer("{", StopReason.LENGTH), FailureKind.TRUNCATED),
        (Answer(error=RuntimeError("x")), FailureKind.PROVIDER_ERROR),
    ],
)
def test_a_response_that_cannot_be_stored_leaves_no_stats(
    app_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: Answer,
    kind: FailureKind,
) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1})
    no_response_files(monkeypatch)
    out = tmp_path / "out"
    run_extract_batch(batch, LOCAL, out, make_local(FakeRunner([answer])), "f" * 40)
    run = check_run(out, pages, local_content())
    assert run.docs[0].failure is not None
    assert run.docs[0].failure.kind is kind
    assert run.docs[0].extract_stats is None


def test_an_answer_that_cannot_be_kept_leaves_no_stats(app_db: Path) -> None:
    """The extractor itself returns no raw response (a number JSON cannot hold), so nothing
    but the read's token counts shows that the model was called."""
    document = new_document()
    runner = FakeRunner([Answer(good(), seconds=float("nan"))])
    (result,) = run_jobs(make_local(runner), LOCAL)
    assert result.failure_kind is FailureKind.PROVIDER_ERROR
    assert len(runner.calls) == 1
    job = Job.objects.get(document=document)
    assert job.raw_response_path is None
    assert job.usage is not None
    assert RESPONSE_NOT_STORED not in (job.failure_detail or "")
    assert read_stats("d1", document, LOCAL) is None


def test_a_page_file_that_is_gone_leaves_no_stats(app_db: Path) -> None:
    document = new_document()
    for path in (app_db / jobs.PAGES_DIR).rglob("p1.png"):
        path.unlink()
    runner = FakeRunner([Answer(good())])
    (result,) = run_jobs(make_local(runner), LOCAL)
    assert result.failure_kind is FailureKind.INTERRUPTED
    assert runner.calls == []
    assert read_stats("d1", document, LOCAL) is None


class SlowRunner(FakeRunner):
    """Takes real time to load and to answer."""

    def load(self) -> None:
        time.sleep(0.2)
        super().load()

    def generate(
        self, turns: Sequence[Turn], images: Sequence[SentImage], deadline: float
    ) -> Generated:
        time.sleep(0.1)
        return super().generate(turns, images, deadline)


def test_the_elapsed_time_is_the_whole_read(app_db: Path) -> None:
    document = new_document()
    runner = SlowRunner([Answer(broken()), Answer(good())])
    run_jobs(make_local(runner), LOCAL)
    stats = read_stats("d1", document, LOCAL)
    assert stats is not None
    # Loading (0.2 s) and both answers (0.1 s each).
    assert 400 <= stats.elapsed_ms < 60_000
    job = Job.objects.get(document=document)
    assert job.started_at is not None
    assert job.finished_at is not None
    exact = (job.finished_at - job.started_at) / timedelta(milliseconds=1)
    assert stats.elapsed_ms == int(exact)


# --- the other extractors keep null ------------------------------------------------------


def test_other_extractors_have_no_stats(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1})
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    store = tmp_path / "store"
    write_record(
        store, make_record(pages["d1"], RecordedOutcome.SUCCESS, good(), {"kept": 1}, None, None)
    )
    url = "https://api.anthropic.com"
    transport = mock_transport(Script(success_reply(good_text(1))))
    contents: dict[str, dict[str, JsonValue]] = {
        "fake": {"extractor": "fake"},
        "replay": {"extractor": "replay", "replay_dir": str(store)},
        "external": external_content(url),
    }
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MDA_COST_LEDGER", str(ledger))
        for kind, content in contents.items():
            config = parse_config(content)
            extractor = (
                make_extractor(url, transport=transport)
                if kind == "external"
                else build_extractor(config)
            )
            out = tmp_path / kind
            run_extract_batch(batch, config, out, extractor, "f" * 40)
            run = check_run(out, pages, content)
            assert run.docs[0].failure is None
            assert stats_of(run) == {"d1": None}
            text = (out / "doc-d1.json").read_text(encoding="utf-8")
            assert text.endswith('"failure": null,\n  "extract_stats": null\n}\n')


# --- T-EXT 3: a failed local read stays on this machine ----------------------------------


class Outgoing:
    """Every connection a socket of this process tries to make; none is made."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.tried: list[object] = []

        def connect(sock: socket.socket, address: object) -> None:
            self.tried.append(address)
            raise ConnectionRefusedError("no connection in this test")

        def resolve(host: object, *args: object, **kwargs: object) -> list[object]:
            self.tried.append(host)
            raise socket.gaierror("no name lookup in this test")

        patch.setattr(socket.socket, "connect", connect)
        patch.setattr(socket.socket, "connect_ex", connect)
        patch.setattr(socket, "getaddrinfo", resolve)


class Made:
    """The external extractors and provider layers that are made."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.names: list[str] = []
        patch.setattr(ExternalExtractor, "__init__", self._noting(ExternalExtractor.__init__))
        patch.setattr(AnthropicLayer, "__init__", self._noting(AnthropicLayer.__init__))

    def _noting(self, init: Callable[..., None]) -> Callable[..., None]:
        def noted(made: object, *args: object, **kwargs: object) -> None:
            self.names.append(type(made).__name__)
            init(made, *args, **kwargs)

        return noted


FAILING: dict[str, tuple[Sequence[Answer], float, FailureKind]] = {
    "malformed": ([Answer(broken())] * 3, 1.0, FailureKind.MALFORMED),
    "timeout": ([Answer("{", StopReason.DEADLINE, 900.0)], 1.0, FailureKind.TIMEOUT),
    "loading": ([], 901.0, FailureKind.TIMEOUT),
    "truncated": ([Answer("{", StopReason.LENGTH)], 1.0, FailureKind.TRUNCATED),
    "exception": ([Answer(error=RuntimeError("x"))], 1.0, FailureKind.PROVIDER_ERROR),
}


@pytest.mark.parametrize("name", sorted(FAILING))
def test_t_ext_3_a_failed_local_read_sends_nothing(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """T-EXT 3: the key and the ledger are there, so only the code keeps the external
    extractor out of a local failure."""
    script, load_seconds, kind = FAILING[name]
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv("MDA_COST_LEDGER", str(ledger))
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    document = new_document()
    outgoing, made = Outgoing(monkeypatch), Made(monkeypatch)
    runner = FakeRunner(script, Clock(), load_seconds)
    (result,) = run_worker(make_local(runner), LOCAL, once=True)
    assert result.failure_kind is kind
    assert Document.objects.get(pk=document.pk).status == DocStatus.READ_FAILED.value
    assert Extraction.objects.filter(document=document).count() == 0
    assert len(runner.calls) == len(script)
    assert outgoing.tried == []
    assert made.names == []
    assert ledger.read_bytes() == b""
    job = Job.objects.get(document=document)
    assert (job.provider_host, job.request_id) == ("local", None)


def test_the_watch_of_t_ext_3_sees_an_external_read(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: the same watch around an external read finds the extractor, its layer
    and the connections."""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv("MDA_COST_LEDGER", str(ledger))
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    for address in ("https://api.anthropic.com", "http://127.0.0.1:9"):
        new_document()
        with pytest.MonkeyPatch.context() as patch:
            outgoing, made = Outgoing(patch), Made(patch)
            config = parse_config(external_content(address))
            (result,) = run_worker(build_extractor(config), config, once=True)
        assert result.failure_kind is FailureKind.PROVIDER_ERROR
        assert outgoing.tried != []
        assert sorted(made.names) == ["AnthropicLayer", "ExternalExtractor"]


# --- as processes ------------------------------------------------------------------------


def write_json(path: Path, content: object) -> Path:
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def probe(
    tmp_path: Path, script: list[tuple[str, str]], args: list[str], env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """``tests/local_probe.py`` with ``script``; the weights' folder is a made-up one."""
    hub = tmp_path / "hub"
    if not hub.exists():
        make_snapshot(hub, local_content())
    file = write_json(tmp_path / "script.json", script)
    return subprocess.run(
        [sys.executable, "-m", "tests.local_probe", str(file), *args],
        cwd=REPO_ROOT,
        env=env | {"HF_HUB_CACHE": str(hub)},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_extract_batch_command_with_the_local_configuration(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"d1": 1, "d2": 1})
    config = write_json(tmp_path / "config.json", local_content())
    out = tmp_path / "out"
    done = probe(
        tmp_path,
        [(broken(), STOP), (good(), STOP), (good(), STOP)],
        ["mda", "extract-batch", str(batch), "--config", str(config), "--out", str(out)],
        clean_env(tmp_path),
    )
    assert done.returncode == 0, done.stderr
    assert "probe: 1 loads, 3 calls" in done.stderr
    run = check_run(out, pages, local_content())
    assert {d: counts(s) for d, s in stats_of(run).items()} == {"d1": (False, 2), "d2": (True, 1)}


@pytest.mark.parametrize("mode", ["none", "before last", "all"])
def test_run_case_has_stats_only_where_the_model_read(tmp_path: Path, mode: str) -> None:
    """Steps: process, confirm_qty, process. The stats are on the process steps whose
    document the model read, also when that read failed, and nowhere else."""
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case", distinct_pages=True)
    config = write_json(tmp_path / "config.json", local_content())
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", str(config), "--out", str(out)]
    if mode != "none":
        args += ["--oracle", str(oracle_dir)]
    if mode == "before last":
        args += ["--oracle-before-last"]
    script = {
        "none": [(good(), STOP), (broken(), STOP), (broken(), STOP), (broken(), STOP)],
        "before last": [(broken(), STOP), (good(), STOP)],
        "all": [],
    }[mode]
    done = probe(tmp_path, script, ["mda", "run-case", *args], clean_env(tmp_path))
    assert done.returncode == 0, done.stderr
    run = load_run_dir(out)
    found = [None if s.extract_stats is None else counts(s.extract_stats) for s in run.steps]
    assert (
        found
        == {
            "none": [(True, 1), None, (False, 3)],
            "before last": [None, None, (False, 2)],
            "all": [None, None, None],
        }[mode]
    )
    loads = 0 if mode == "all" else 1
    assert f"probe: {loads} loads, {len(script)} calls" in done.stderr
    assert (run.steps[2].status is DocStatus.READ_FAILED) == (mode == "none")
    read = {"none": 2, "before last": 1, "all": 0}[mode]
    assert len(load_raw_responses(out)) == read


def worker_env(data: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MDA_")}
    return env | {
        "MDA_DATA_DIR": str(data),
        "MDA_SECRET_KEY": "worker-test-key-not-a-secret",
        "DJANGO_SETTINGS_MODULE": "mda.settings",
    }


def test_the_worker_runs_with_the_local_configuration(app_db: Path, tmp_path: Path) -> None:
    first, second = new_document(1), new_document(2)
    config = write_json(tmp_path / "config.json", local_content())
    done = probe(
        tmp_path,
        [(good(), STOP), ("{", LENGTH)],
        ["manage", "worker", "--config", str(config), "--once"],
        worker_env(app_db),
    )
    assert done.returncode == 0, done.stderr
    assert "succeeded" in done.stdout
    assert "failed (truncated)" in done.stdout
    statuses = [Document.objects.get(pk=d.pk).status for d in (first, second)]
    assert statuses == [DocStatus.REVIEW.value, DocStatus.READ_FAILED.value]
    assert Job.objects.get(document=first).config_id == LOCAL.config_id


# --- configurations that cannot start ----------------------------------------------------


@pytest.mark.parametrize("problem", ["no weights", "bad key"])
def test_commands_that_cannot_start_write_nothing(tmp_path: Path, problem: str) -> None:
    """The real commands: with an empty weights folder (and, where the extra is not
    installed, without the packages) the exit codes are those of the external extractor
    without a key."""
    content = local_content() if problem == "no weights" else local_content(thinking="on")
    config = str(write_json(tmp_path / "config.json", content))
    batch = tmp_path / "batch"
    make_batch(batch, {"d1": 1})
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    env = clean_env(tmp_path) | {"HF_HUB_CACHE": str(tmp_path / "empty")}
    out = tmp_path / "out"
    tail = ["--config", config, "--out", str(out)]
    case = ["run-case", str(folder), "--level", "clean", *tail]
    before_last = ["--oracle", str(oracle_dir), "--oracle-before-last"]
    for args in (["extract-batch", str(batch), *tail], case, [*case, *before_last]):
        done = subprocess.run(
            [str(MDA), *args], env=env, capture_output=True, text=True, timeout=180, check=False
        )
        assert done.returncode == EXIT_USAGE, done.stderr
        assert "Traceback" not in done.stderr
        assert not out.exists()
        assert list((tmp_path / "tmpdir").iterdir()) == []
        if problem == "no weights":
            assert "the local extractor cannot start" in done.stderr
            assert "nothing called or written" in done.stderr
            assert "--extra local" in done.stderr or "hf download" in done.stderr
    data = tmp_path / "data"
    data.mkdir()
    done = subprocess.run(
        [sys.executable, "manage.py", "worker", "--config", config, "--once"],
        cwd=REPO_ROOT,
        env=worker_env(data) | {"HF_HUB_CACHE": str(tmp_path / "empty")},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 1
    assert "not started: " in done.stderr
    assert "Traceback" not in done.stderr


def test_a_case_with_every_document_given_needs_no_runner(tmp_path: Path) -> None:
    folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
    config = str(write_json(tmp_path / "config.json", local_content()))
    out = tmp_path / "out"
    args = [str(folder), "--level", "clean", "--config", config, "--out", str(out)]
    done = subprocess.run(
        [str(MDA), "run-case", *args, "--oracle", str(oracle_dir)],
        env=clean_env(tmp_path) | {"HF_HUB_CACHE": str(tmp_path / "empty")},
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert [s.extract_stats for s in load_run_dir(out).steps] == [None] * 3


def test_the_built_extractor_is_the_local_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_snapshot(tmp_path / "hub", local_content())
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setattr("mda.extract.runner_mlx.check_installed", lambda versions: None)
    made = Made(monkeypatch)
    assert isinstance(build_extractor(LOCAL), LocalExtractor)
    assert made.names == []
