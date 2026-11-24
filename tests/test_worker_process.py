"""The worker as separate processes on one file database (T-JOB 4).

The first worker is ``tests/worker_probe.py`` (``mda.jobs.run_worker`` with an
extractor that waits for a release file); the others are the real management
command ``manage.py worker``. Both read the data folder from ``MDA_DATA_DIR``.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from mdcontract.enums import DocStatus

from mda.models import Document, Event, Extraction, Job
from tests.test_jobs import new_document

REPO_ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = 60


def _env(data: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MDA_")}
    env["MDA_DATA_DIR"] = str(data)
    env["MDA_SECRET_KEY"] = "worker-test-key-not-a-secret"
    env["DJANGO_SETTINGS_MODULE"] = "mda.settings"
    return env


def _probe(data: Path, started: Path, release: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "tests.worker_probe", str(started), str(release)],
        cwd=REPO_ROOT,
        env=_env(data),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_for(path: Path, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + TIMEOUT
    while not path.exists():
        if process.poll() is not None:
            _out, err = process.communicate()
            raise AssertionError(f"probe ended early ({process.returncode}): {err}")
        if time.monotonic() > deadline:
            process.kill()
            raise AssertionError("probe did not start its job")
        time.sleep(0.05)


def _command_worker(data: Path, config: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "manage.py", "worker", "--config", str(config), "--once"],
        cwd=REPO_ROOT,
        env=_env(data),
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=False,
    )


def _job(document: Document) -> Job:
    return Job.objects.filter(document=document).order_by("-id")[0]


def test_t_job_4_one_worker_at_a_time(app_db: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"extractor": "fake"}), encoding="utf-8")
    first_doc = new_document(shade=1)
    started = tmp_path / "started"
    release = tmp_path / "release"
    first = _probe(app_db, started, release)
    try:
        _wait_for(started, first)
        assert _job(first_doc).status == "running"
        assert Document.objects.get(pk=first_doc.pk).status == DocStatus.READING.value

        # A second worker cannot take the lock and ends without touching the job.
        second = _command_worker(app_db, config)
        assert second.returncode != 0
        assert "another worker holds worker.lock" in second.stderr
        job = _job(first_doc)
        assert (job.status, job.failure_kind) == ("running", None)

        # The first worker's job is not cut off: it finishes when released.
        release.write_text("go\n", encoding="utf-8")
        _out, err = first.communicate(timeout=TIMEOUT)
    finally:
        if first.poll() is None:
            first.kill()
            first.communicate()
    assert first.returncode == 0, err
    assert _job(first_doc).status == "succeeded"
    assert Document.objects.get(pk=first_doc.pk).status == DocStatus.REVIEW.value
    assert Extraction.objects.filter(document=first_doc).count() == 1


def test_t_job_4_restarted_worker_marks_the_dead_workers_job(app_db: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"extractor": "fake"}), encoding="utf-8")
    document = new_document(shade=2)
    started = tmp_path / "started"
    dead = _probe(app_db, started, tmp_path / "never")
    try:
        _wait_for(started, dead)
    finally:
        dead.kill()
        dead.communicate(timeout=TIMEOUT)
    assert _job(document).status == "running"
    assert Document.objects.get(pk=document.pk).status == DocStatus.READING.value

    restarted = _command_worker(app_db, config)
    assert restarted.returncode == 0, restarted.stderr
    job = _job(document)
    assert (job.status, job.failure_kind) == ("failed", "interrupted")
    assert Document.objects.get(pk=document.pk).status == DocStatus.READ_FAILED.value
    last = Event.objects.filter(document=document).order_by("-id")[0]
    assert (last.from_status, last.to_status, last.actor) == ("reading", "read_failed", "worker")
    assert Extraction.objects.count() == 0
