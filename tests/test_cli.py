import subprocess
import sys

import pytest

import mda
from mda.cli import EXIT_NOT_IMPLEMENTED, PLACEHOLDER_COMMANDS, main


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"mda {mda.__version__}"


def test_package_version_matches_pyproject() -> None:
    import tomllib
    from pathlib import Path

    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    with pyproject.open("rb") as f:
        version = tomllib.load(f)["project"]["version"]
    assert mda.__version__ == version


@pytest.mark.parametrize("command", sorted(PLACEHOLDER_COMMANDS))
def test_placeholder_commands_fail(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    code = main([command, "anything", "--config", "x"])
    assert code == EXIT_NOT_IMPLEMENTED
    assert code != 0
    assert "not implemented" in capsys.readouterr().err


def test_no_command_is_an_error() -> None:
    assert main([]) != 0


def test_installed_console_script() -> None:
    from pathlib import Path

    script = Path(sys.executable).parent / "mda"
    assert script.exists(), "the mda console script is not installed in this environment"
    version = subprocess.run(
        [str(script), "--version"], capture_output=True, text=True, check=False
    )
    assert version.returncode == 0
    assert version.stdout.strip() == f"mda {mda.__version__}"
    stub = subprocess.run([str(script), "load-master"], capture_output=True, text=True, check=False)
    assert stub.returncode == EXIT_NOT_IMPLEMENTED


def test_module_entry_point_runs() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "mda.cli", "run-case"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == EXIT_NOT_IMPLEMENTED
    assert "not implemented" in result.stderr
