"""SIGTERM during ``mda run-case`` and ``mda extract-batch`` (``docs/RUN_CASE.md``,
``docs/JOBS.md``): the command ends with 143 and leaves no temporary folder (its database
and data folder), no hidden staging folder next to ``--out`` and no ``--out``.

Each run is a separate Python process that runs ``mda.cli.main`` with one function slowed
down after Django is set up, prints a marker when it gets there, and is sent SIGTERM then.
"""

import signal
import subprocess
import sys
from pathlib import Path

import pytest
from mdcontract.layout import load_run_dir

from tests.test_extract_batch import make_batch
from tests.test_run_case import app_world_case, clean_env

PAUSE = """
import sys
import time

import mda.cli as cli

point = sys.argv[1]
setup = cli._setup_django


def pause(seconds: float = 120) -> None:
    print("PAUSED", flush=True)
    time.sleep(seconds)


if point in ("cleanup", "batch-cleanup"):
    import shutil
    import tempfile
    from pathlib import Path

    real_rmtree = shutil.rmtree

    def slow_rmtree(path, *args, **kwargs):
        # The removal of the command's own temporary folder, as tempfile calls it.
        if Path(path).name.startswith(("mda-run-case-", "mda-extract-batch-")):
            pause(2)
        return real_rmtree(path, *args, **kwargs)

    shutil.rmtree = slow_rmtree
    # How TemporaryDirectory reaches rmtree differs between 3.12 releases: 3.12.3 (Ubuntu
    # 24.04) binds it at import ("from shutil import rmtree as _rmtree"), later ones look
    # up shutil.rmtree at each call. Hook both, so the pause happens inside the removal
    # on either; the test fails (no PAUSED line) if neither is reached.
    if getattr(tempfile, "_rmtree", None) is real_rmtree:
        tempfile._rmtree = slow_rmtree


def patched(folder):
    setup(folder)
    if point == "read":
        import mda.run_case as module

        real = module._process

        def slow(*args):
            real(*args)
            pause()

        module._process = slow
    elif point == "staged":
        import mda.run_case as module

        module._check_folder = lambda folder: pause()
    elif point == "batch":
        import mda.batch as module

        real_pending = module.run_pending

        def slow_pending(*args):
            done = real_pending(*args)
            pause()
            return done

        module.run_pending = slow_pending


cli._setup_django = patched
raise SystemExit(cli.main(sys.argv[2:]))
"""


def start(tmp_path: Path, point: str) -> tuple[subprocess.Popen[str], Path]:
    config = tmp_path / "config.json"
    config.write_text('{"extractor": "fake"}', encoding="utf-8")
    out = tmp_path / "work" / "out"
    out.parent.mkdir()
    if point.startswith("batch"):
        batch = tmp_path / "batch"
        make_batch(batch, {"d1": 1})
        args = ["extract-batch", str(batch), "--config", str(config), "--out", str(out)]
    else:
        folder, oracle_dir, _initial = app_world_case(tmp_path / "case")
        args = ["run-case", str(folder), "--level", "clean", "--config", str(config)]
        args += ["--out", str(out), "--oracle", str(oracle_dir)]
    process = subprocess.Popen(
        [sys.executable, "-c", PAUSE, point, *args],
        env=clean_env(tmp_path),
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return process, out


@pytest.mark.parametrize("point", ["cleanup", "batch-cleanup"])
def test_sigterm_during_the_cleanup_is_held_off(tmp_path: Path, point: str) -> None:
    # The run is done and its temporary folder is being removed when SIGTERM comes: the
    # removal is not cut short, and the finished run keeps its exit code 0.
    process, out = start(tmp_path, point)
    try:
        assert process.stdout is not None
        line = process.stdout.readline()
        assert line.strip() == "PAUSED", process.communicate(timeout=60)
        assert out.is_dir()  # published before the cleanup
        process.send_signal(signal.SIGTERM)
        _stdout, stderr = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 0, stderr
    assert list((tmp_path / "tmpdir").iterdir()) == []
    load_run_dir(out)


@pytest.mark.parametrize("point", ["read", "staged", "batch"])
def test_sigterm_leaves_nothing_behind(tmp_path: Path, point: str) -> None:
    process, out = start(tmp_path, point)
    tmpdir = tmp_path / "tmpdir"
    try:
        assert process.stdout is not None
        line = process.stdout.readline()
        assert line.strip() == "PAUSED", process.communicate(timeout=60)
        # Mid-run: the temporary folder is there, and at "staged" the hidden folder too.
        assert [p.name for p in tmpdir.iterdir() if p.name.startswith("mda-")] != []
        staging = [p.name for p in out.parent.iterdir()]
        assert (staging != []) is (point == "staged")
        process.send_signal(signal.SIGTERM)
        _stdout, stderr = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 128 + signal.SIGTERM, stderr
    assert list(tmpdir.iterdir()) == []
    assert list(out.parent.iterdir()) == []
