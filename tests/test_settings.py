"""Settings that come from the environment, and the project's system checks."""

import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import override_settings

from mda.apps import check_secret_key

REPO = Path(__file__).resolve().parent.parent


def _settings_in_subprocess(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MDA_")}
    return subprocess.run(
        [sys.executable, "-c", "import mda.settings as s; print(s.DATA_DIR)"],
        cwd=REPO,
        env={**clean, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_relative_data_dir_is_refused() -> None:
    result = _settings_in_subprocess({"MDA_DATA_DIR": "relative/data"})
    assert result.returncode != 0
    assert "MDA_DATA_DIR must be an absolute path" in result.stderr


def test_absolute_data_dir_is_used(tmp_path: Path) -> None:
    result = _settings_in_subprocess({"MDA_DATA_DIR": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(tmp_path)


def test_default_data_dir_is_inside_the_repository() -> None:
    result = _settings_in_subprocess({})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(REPO / "var")


def test_development_key_needs_debug() -> None:
    dev = settings.DEV_SECRET_KEY
    with override_settings(DEBUG=False, SECRET_KEY=dev):
        errors = check_secret_key(None)
    assert [e.id for e in errors] == ["mda.E001"]
    with override_settings(DEBUG=True, SECRET_KEY=dev):
        assert check_secret_key(None) == []
    with override_settings(DEBUG=False, SECRET_KEY="a-real-key-from-the-environment"):
        assert check_secret_key(None) == []


def test_secret_check_is_registered() -> None:
    from django.core import checks

    with override_settings(DEBUG=False, SECRET_KEY=settings.DEV_SECRET_KEY):
        errors = checks.run_checks()
    assert "mda.E001" in [e.id for e in errors]
    assert "mda.E001" not in [e.id for e in checks.run_checks()]


def test_development_key_blocks_management_commands(tmp_path: Path) -> None:
    """migrate runs the system checks, so a command started without a key and
    without MDA_DEBUG=1 stops (mda subcommands that migrate must set one)."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MDA_")}
    result = subprocess.run(
        [sys.executable, "manage.py", "migrate"],
        cwd=REPO,
        env={**clean, "MDA_DATA_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "mda.E001" in result.stderr
