"""``mda extract-batch`` and G5 (T-JOB 8, T-GATE 5; plan 5.2 and the call rules
of the WI-007 brief 3.1).

In process, ``run_extract_batch`` runs on the test database; as a process, the
``mda`` console script runs with no ``MDA_*`` variable and no
``DJANGO_SETTINGS_MODULE``. Every output folder is read back with
``mdcontract.layout.load_run_dir``.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import mdcontract
import pytest
from mdcontract.enums import DocStatus, FailureKind, OracleMode, RunCommand
from mdcontract.layout import load_raw_responses, load_run_dir, page_files
from mdcontract.run import RunOutput
from pydantic import JsonValue

from mda.batch import UNKNOWN_COMMIT, app_commit, run_extract_batch
from mda.config import parse_config
from mda.digest import page_list_sha256, sha256_hex
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.models import Document, Extraction, Job
from tests.samples import png
from tests.test_jobs import new_document, run_jobs

REPO_ROOT = Path(__file__).resolve().parent.parent
MDA = Path(sys.executable).parent / "mda"
CONTRACT_BATCH = REPO_ROOT / "vendor" / "contract" / "examples" / "example_layout" / "extract_batch"
EXIT_USAGE = 2

FAILING = {
    "dtimeout": (FakeOutcome.TIMEOUT, FailureKind.TIMEOUT),
    "dmalformed": (FakeOutcome.MALFORMED, FailureKind.MALFORMED),
    "dsemantic": (FakeOutcome.SEMANTIC, FailureKind.MALFORMED),
    "drefusal": (FakeOutcome.REFUSAL, FailureKind.REFUSAL),
    "dtruncated": (FakeOutcome.TRUNCATED, FailureKind.TRUNCATED),
    "dprovider": (FakeOutcome.PROVIDER_ERROR, FailureKind.PROVIDER_ERROR),
}


def make_batch(root: Path, docs: dict[str, int]) -> dict[str, list[bytes]]:
    """A batch folder with ``docs`` (id to page count); returns the page bytes."""
    pages: dict[str, list[bytes]] = {}
    for number, (ident, count) in enumerate(sorted(docs.items())):
        folder = root / ident
        folder.mkdir(parents=True)
        pages[ident] = []
        for page in range(1, count + 1):
            data = png((300, 420), number * 10 + page)
            (folder / f"p{page}.png").write_bytes(data)
            pages[ident].append(data)
    return pages


def check_run(out: Path, pages: dict[str, list[bytes]], config: dict[str, JsonValue]) -> RunOutput:
    run = load_run_dir(out)
    assert run.run.command is RunCommand.EXTRACT_BATCH
    assert (run.run.level, run.run.case_id, run.run.oracle) == (None, None, OracleMode.NONE)
    assert run.run.config == config
    assert run.run.config_id == parse_config(dict(config)).config_id
    assert run.run.contract_version == mdcontract.__version__
    assert run.run.app_commit
    assert run.steps == []
    assert [d.doc for d in run.docs] == sorted(pages)
    assert [(h.doc, h.page, h.sha256) for h in run.run.pages] == [
        (ident, n, sha256_hex(data))
        for ident in sorted(pages)
        for n, data in enumerate(pages[ident], start=1)
    ]
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [
            "run.json",
            *(f"doc-{ident}.json" for ident in pages),
            *(f"raw-{ident}.json" for ident in pages),
        ]
    )
    # Every document has its raw response file, and it reads back as the contract's
    # RawResponses naming its own document.
    raws = load_raw_responses(out)
    assert sorted(r.doc for r in raws) == sorted(pages)
    # The last call of a document agrees with its doc file: success for an
    # extraction, the failure's kind for a failed read, except that a complete
    # answer stays success when the job failed after it for its own reasons (its
    # cost or result could not be recorded). The local extractor can also run out of time
    # after an answer was refused and before it asks again: the read is a timeout, and the
    # last call keeps its own kind, malformed.
    last = {r.doc: r.attempts[-1].outcome for r in raws if r.attempts}
    after_the_call = {FailureKind.PROVIDER_ERROR, FailureKind.INTERRUPTED}
    for doc in run.docs:
        if doc.doc not in last:
            continue
        if doc.failure is None:
            assert last[doc.doc] == "success"
        elif last[doc.doc] == "success":
            assert doc.failure.kind in after_the_call
        elif (config["extractor"], doc.failure.kind) == ("local", FailureKind.TIMEOUT):
            assert last[doc.doc] in {"timeout", "malformed"}
        else:
            assert last[doc.doc] == doc.failure.kind
    return run


# --- in process ------------------------------------------------------------------------


def test_extract_batch_round_trips_through_load_run_dir(app_db: Path, tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, {"q3v8m": 2, "h6r2c": 1, "a1b2c": 1})
    content: dict[str, JsonValue] = {
        "extractor": "fake",
        "prompt": "v1",
        "fake_outcomes": {page_list_sha256(pages["h6r2c"]): "timeout"},
    }
    config = parse_config(content)
    fake = FakeExtractor(by_pages=config.fake_outcomes)
    out = tmp_path / "out"
    written = run_extract_batch(batch, config, out, fake, "f" * 40)
    run = check_run(out, pages, content)
    assert run.docs == written
    assert run.run.app_commit == "f" * 40
    by_doc = {d.doc: d for d in run.docs}
    assert by_doc["h6r2c"].failure is not None
    assert by_doc["h6r2c"].failure.kind is FailureKind.TIMEOUT
    assert by_doc["q3v8m"].extraction is not None
    assert [line.line_id for line in by_doc["q3v8m"].extraction.lines] == ["p1-1", "p2-1"]
    # The extractor saw the page files' bytes, nothing about the batch folder.
    assert sorted(call.pages for call in fake.received) == sorted(pages.values())


def test_g5_t_job_8_failed_reads_never_become_review(app_db: Path, tmp_path: Path) -> None:
    # In the application: after each T-JOB 2 failure the document is not review
    # and no extraction exists.
    for number, (outcome, kind) in enumerate(FAILING.values()):
        document = new_document(shade=number)
        run_jobs(FakeExtractor(outcome))
        assert Document.objects.get(pk=document.pk).status == DocStatus.READ_FAILED.value
        assert Job.objects.filter(document=document).get().failure_kind == kind.value
    assert not Document.objects.filter(status=DocStatus.REVIEW.value).exists()
    assert Extraction.objects.count() == 0

    # In extract-batch's run folder: every failure is there with its kind.
    batch = tmp_path / "batch"
    pages = make_batch(batch, dict.fromkeys([*FAILING, "dgood"], 1))
    by_pages: dict[str, JsonValue] = {
        page_list_sha256(pages[ident]): o.value for ident, (o, _k) in FAILING.items()
    }
    content: dict[str, JsonValue] = {"extractor": "fake", "fake_outcomes": by_pages}
    config = parse_config(content)
    out = tmp_path / "out"
    run_extract_batch(
        batch, config, out, FakeExtractor(by_pages=config.fake_outcomes), UNKNOWN_COMMIT
    )
    run = check_run(out, pages, content)
    kinds = {d.doc: (None if d.failure is None else d.failure.kind) for d in run.docs}
    assert kinds == {ident: kind for ident, (_o, kind) in FAILING.items()} | {"dgood": None}
    for doc in run.docs:
        assert (doc.extraction is None) == (doc.failure is not None)


# --- as a process ----------------------------------------------------------------------


def clean_env(tmp_path: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MDA_") and k != "DJANGO_SETTINGS_MODULE"
    }
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env["TMPDIR"] = str(tmpdir)
    return env


def run_mda(
    args: list[str], env: dict[str, str], cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(MDA), *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_g5_through_the_mda_command(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    pages = make_batch(batch, dict.fromkeys([*FAILING, "dgood"], 1) | {"dtwo": 2})
    content: dict[str, JsonValue] = {
        "extractor": "fake",
        "fake_outcomes": {
            page_list_sha256(pages[ident]): o.value for ident, (o, _k) in FAILING.items()
        },
    }
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(content, indent=1), encoding="utf-8")
    out = tmp_path / "out"
    env = clean_env(tmp_path)
    var_existed = (REPO_ROOT / "var").exists()
    done = run_mda(
        ["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)],
        env,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    run = check_run(out, pages, content)
    kinds = {d.doc: (None if d.failure is None else d.failure.kind) for d in run.docs}
    assert kinds == {ident: k for ident, (_o, k) in FAILING.items()} | {"dgood": None, "dtwo": None}
    # Its own temporary data folder is gone, and nothing went to the repository.
    assert list((tmp_path / "tmpdir").iterdir()) == []
    assert (REPO_ROOT / "var").exists() == var_existed
    assert not (tmp_path / "var").exists()


def test_extract_batch_ignores_the_data_folder_variable(tmp_path: Path) -> None:
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    env = clean_env(tmp_path) | {
        "MDA_DATA_DIR": str(decoy),
        "MDA_DEBUG": "1",
        "DJANGO_SETTINGS_MODULE": "no.such.settings",
    }
    out = tmp_path / "out"
    done = run_mda(
        ["extract-batch", str(CONTRACT_BATCH), "--config", str(config_file), "--out", str(out)],
        env,
    )
    assert done.returncode == 0, done.stderr
    assert list(decoy.iterdir()) == []
    pages = {
        doc.name: [p.read_bytes() for p in page_files(doc)]
        for doc in sorted(CONTRACT_BATCH.iterdir())
        if doc.is_dir()
    }
    check_run(out, pages, {"extractor": "fake"})


def test_replay_through_the_mda_command(tmp_path: Path) -> None:
    from mda.extract.replay import RecordedOutcome, make_record, write_record
    from tests.test_extract_finish import example_text

    batch = tmp_path / "batch"
    pages = make_batch(batch, {"r1": 2, "r2": 1})
    store = tmp_path / "store"
    write_record(
        store,
        make_record(pages["r1"], RecordedOutcome.SUCCESS, example_text(), {"kept": 1}, None, None),
    )
    content: dict[str, JsonValue] = {"extractor": "replay", "replay_dir": str(store)}
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(content), encoding="utf-8")
    out = tmp_path / "out"
    done = run_mda(
        ["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)],
        clean_env(tmp_path),
    )
    assert done.returncode == 0, done.stderr
    run = check_run(out, pages, content)
    first, second = run.docs
    assert first.extraction is not None
    assert len(first.extraction.lines) == 3
    assert second.failure is not None
    assert second.failure.kind is FailureKind.PROVIDER_ERROR
    assert "no stored response" in second.failure.detail


@pytest.mark.parametrize("kind", ["file inside", "hidden file inside", "a file", "empty folder"])
def test_out_must_not_exist(tmp_path: Path, kind: str) -> None:
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    if kind == "a file":
        out.write_text("x", encoding="utf-8")
    elif kind == "empty folder":
        out.mkdir()
    else:
        out.mkdir()
        (out / ("keep.txt" if kind == "file inside" else ".partial")).write_text("x")
    env = clean_env(tmp_path)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    done = run_mda(
        ["extract-batch", str(CONTRACT_BATCH), "--config", str(config_file), "--out", str(out)],
        env,
    )
    assert done.returncode == EXIT_USAGE
    assert "nothing written" in done.stderr
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


@pytest.mark.parametrize(
    "config",
    ['{"extractor": "external"}', '{"extractor": "fake", "temperature": 0}', "[]", "{bad"],
)
def test_bad_config_writes_nothing(tmp_path: Path, config: str) -> None:
    config_file = tmp_path / "config.json"
    config_file.write_text(config, encoding="utf-8")
    out = tmp_path / "out"
    done = run_mda(
        ["extract-batch", str(CONTRACT_BATCH), "--config", str(config_file), "--out", str(out)],
        clean_env(tmp_path),
    )
    assert done.returncode == EXIT_USAGE
    assert not out.exists()


def test_refused_page_fails_the_command_without_output(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    make_batch(batch, {"good": 1})
    (batch / "bad").mkdir()
    (batch / "bad" / "p1.png").write_bytes(b"not an image at all")
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    done = run_mda(
        ["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)],
        clean_env(tmp_path),
    )
    assert done.returncode == 1
    assert "bad: upload refused" in done.stderr
    assert not out.exists() or list(out.iterdir()) == []


def test_bad_batch_layout_fails_without_output(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    make_batch(batch, {"doc": 1})
    shutil.copy(batch / "doc" / "p1.png", batch / "doc" / "p3.png")
    config_file = tmp_path / "config.json"
    config_file.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "out"
    done = run_mda(
        ["extract-batch", str(batch), "--config", str(config_file), "--out", str(out)],
        clean_env(tmp_path),
    )
    assert done.returncode == 1
    assert not out.exists() or list(out.iterdir()) == []


# --- app_commit ------------------------------------------------------------------------


def test_app_commit_outside_git_is_unknown(tmp_path: Path) -> None:
    assert app_commit(tmp_path) == UNKNOWN_COMMIT


def test_app_commit_in_the_repository() -> None:
    commit = app_commit()
    if (REPO_ROOT / ".git").exists() and shutil.which("git") is not None:
        assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", commit), commit
    else:
        # The CI container runs from ``git archive`` without ``.git``.
        assert commit == UNKNOWN_COMMIT
