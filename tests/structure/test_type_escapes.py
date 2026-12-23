"""Count the ways around the type checker, and pin the checker and linter
configuration. To raise a number or change a setting, change it here in the same
change, and say why in a comment beside it."""

import tomllib
from pathlib import Path

from tools.repo_rules import type_escapes
from tools.repo_rules.common import REPO_ROOT, repo_files

# Expected counts over the repository (vendor/ excluded). Every increase needs
# a reason written here.
EXPECTED = {
    # 1: mda/pages.py imports pypdfium2, which ships no type information
    # (no py.typed, no stubs). One import site; its values are checked at run time.
    "type_ignore": 1,
    "mypy_comment": 0,
    "cast": 0,
    "any": 0,
    "no_type_check": 0,
    "noqa": 0,
}

# The whole [tool.mypy] table. Overrides, extra exclusions and disabled error
# codes are changes to this dictionary, so they show up in review.
EXPECTED_MYPY = {
    "python_version": "3.12",
    "strict": True,
    "warn_unused_ignores": True,
    "warn_unreachable": True,
    "enable_error_code": ["ignore-without-code", "redundant-expr", "truthy-bool"],
    "plugins": ["mypy_django_plugin.main"],
    "files": ["mda", "tools", "scripts", "tests", "manage.py"],
    "exclude": ["^vendor/"],
}

# The whole [tool.ruff] table except the banned-api messages, which
# tests/structure/test_banned_imports.py compares by name.
EXPECTED_RUFF = {
    "target-version": "py312",
    "line-length": 100,
    "extend-exclude": ["vendor"],
    "lint": {
        "select": [
            "E",
            "W",
            "F",
            "I",
            "B",
            "UP",
            "ANN",
            "PGH",
            "TID",
            "DTZ",
            "C4",
            "SIM",
            "PT",
            "RUF",
            "SLF",
        ],
        # Confusable characters: Korean text and full-width digits are
        # legitimate test inputs in this project.
        "ignore": ["RUF001", "RUF002", "RUF003"],
        "flake8-tidy-imports": {"ban-relative-imports": "parents"},
    },
}

# The pytest table: narrowing testpaths or relaxing warnings would silently drop
# checks.
EXPECTED_PYTEST = {
    "testpaths": ["tests"],
    "pythonpath": ["."],
    "addopts": ["-ra", "--strict-markers", "--strict-config", "--ignore=vendor"],
    "markers": ["browser: drives a real Chromium (left out with CI_SKIP_BROWSER=1, docs/CI.md)"],
    "filterwarnings": ["error::django.utils.deprecation.RemovedInDjango60Warning"],
}

# Configuration files that would override or extend pyproject.toml for mypy,
# ruff or pytest. None may exist anywhere in the repository.
FOREIGN_CONFIG_NAMES = frozenset(
    {
        "mypy.ini",
        ".mypy.ini",
        "setup.cfg",
        "ruff.toml",
        ".ruff.toml",
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "tox.ini",
        ".ignore",  # ruff skips paths listed here
    }
)

# Every line of scripts/ci.sh that is not a comment: no exported variable or
# extra command can slip in beside the pinned steps.
CI_SCRIPT_CODE = [
    "set -u",
    "if locale -a 2>/dev/null | grep -qi '^en_US\\.utf-\\{0,1\\}8$'; then",
    "  export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8",
    "else",
    "  export LANG=C.UTF-8 LC_ALL=C.UTF-8",
    "fi",
    "export PYTHONUTF8=1 PYTHONIOENCODING=utf-8",
    'cd "$(dirname "$0")/.." || exit 2',
    'failed=""',
    "step() {",
    '  name="$1"',
    "  shift",
    '  echo "==> $name: $*"',
    '  if "$@"; then',
    '    echo "<== $name: ok"',
    "  else",
    "    status=$?",
    '    echo "<== $name: FAILED (exit $status)"',
    '    failed="$failed $name"',
    "  fi",
    "}",
    "step sync uv sync --locked",
    "step ruff-check uv run --locked ruff check .",
    "step ruff-format uv run --locked ruff format --check .",
    "step mypy uv run --locked mypy",
    'if [ "${CI_SKIP_BROWSER:-}" = 1 ]; then',
    '  step pytest uv run --locked pytest -m "not browser"',
    "  if listed=$(uv run --locked pytest --collect-only -q -m browser) &&",
    "    skipped=$(printf '%s\\n' \"$listed\" | grep -c '^tests/.*::'); then",
    "    :",
    "  else",
    '    echo "$listed"',
    '    skipped="AN UNKNOWN NUMBER OF"',
    '    failed="$failed browser-count"',
    "  fi",
    "else",
    "  step pytest uv run --locked pytest",
    '  skipped=""',
    "fi",
    "step licenses uv run --locked python scripts/check_licenses.py",
    'if [ -n "$skipped" ]; then',
    '  echo "############################################################"',
    '  echo "##  CI_SKIP_BROWSER=1: $skipped BROWSER TESTS WERE NOT RUN"',
    '  echo "############################################################"',
    "fi",
    'if [ -n "$failed" ]; then',
    '  echo "CI FAILED:$failed"',
    "  exit 1",
    "fi",
    'echo "CI OK"',
]


def _pyproject() -> dict[str, object]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)


def test_repository_escape_counts() -> None:
    counts = type_escapes.count_repo(REPO_ROOT)
    assert counts.totals() == EXPECTED, counts.found


def test_counter_resolves_aliases_and_comments() -> None:
    planted = "\n".join(
        [
            "# mypy: ignore_errors",
            "import typing",
            "import typing as t",
            "from typing import Any as Loose",
            "from typing import cast as coerce",
            "from typing import no_type_check",
            "x = coerce(int, '1')  # type: ignore[assignment]",
            "y = typing.cast(str, 1)",
            "z: Loose = 1",
            "w: t.Any = 2",
            "v: 'list[Loose]' = []",
            "u = memoryview(b'ab').cast('B')",  # a method named cast is not typing.cast
            "@no_type_check",
            "def f(a: int) -> int:",
            "    return a  # TYPE: IGNORE",
            "s = 'a string mentioning type: ignore and cast(x) and Any'",
            "# mypy: disable_error_code=misc",
            "t = x._private  # noqa: SLF001",
        ]
    )
    counts = type_escapes.count_source(planted, "planted.py")
    # Import lines count too: Any as Loose, cast as coerce, no_type_check.
    assert counts.totals() == {
        "type_ignore": 2,
        "mypy_comment": 2,
        "cast": 3,
        "any": 4,
        "no_type_check": 2,
        "noqa": 1,
    }, counts.found


def test_review_reproduction_is_counted() -> None:
    planted = "\n".join(
        [
            "# mypy: ignore_errors",
            "import json",
            "from typing import Any as Loose",
            "from typing import cast as coerce",
            "from typing import no_type_check",
            "",
            "def total(raw: str) -> int:",
            "    data: Loose = json.loads(raw)",
            "    wrong: int = 'not an int'",
            "    return coerce(int, data['a']) + wrong",
            "",
            "@no_type_check",
            "def add(a: int, b: int) -> int:",
            "    return a + 'b'",
        ]
    )
    totals = type_escapes.count_source(planted).totals()
    assert totals["mypy_comment"] == 1
    assert totals["any"] == 2
    assert totals["cast"] == 2
    assert totals["no_type_check"] == 2


def test_re_export_module_is_counted() -> None:
    """RE: a module that only re-exports Any and cast under other names."""
    reexport = "from typing import Any as Loose\nfrom typing import cast as coerce\n"
    reexport += '__all__ = ["Loose", "coerce"]\n'
    totals = type_escapes.count_source(reexport, "mda/typing_.py").totals()
    assert totals["any"] == 1
    assert totals["cast"] == 1


def test_mypy_table_is_exactly_the_expected_one() -> None:
    tool = _pyproject()["tool"]
    assert isinstance(tool, dict)
    assert tool["mypy"] == EXPECTED_MYPY
    assert tool["django-stubs"] == {"django_settings_module": "mda.settings"}


def test_ruff_table_is_exactly_the_expected_one() -> None:
    tool = _pyproject()["tool"]
    assert isinstance(tool, dict)
    ruff = dict(tool["ruff"])
    lint = dict(ruff["lint"])
    tidy = dict(lint["flake8-tidy-imports"])
    tidy.pop("banned-api")
    lint["flake8-tidy-imports"] = tidy
    ruff["lint"] = lint
    assert ruff == EXPECTED_RUFF


def test_pytest_table_is_exactly_the_expected_one() -> None:
    tool = _pyproject()["tool"]
    assert isinstance(tool, dict)
    assert tool["pytest"] == {"ini_options": EXPECTED_PYTEST}


def test_no_foreign_tool_configuration() -> None:
    # vendor/ is skipped: the tools exclude it and do not read configuration there.
    own = [rel for rel in repo_files(REPO_ROOT) if not rel.startswith("vendor/")]
    found = [rel for rel in own if Path(rel).name in FOREIGN_CONFIG_NAMES]
    nested = [rel for rel in own if Path(rel).name == "pyproject.toml" and rel != "pyproject.toml"]
    assert found == []
    assert nested == []


def test_ci_script_runs_the_pinned_steps() -> None:
    lines = (REPO_ROOT / "scripts" / "ci.sh").read_text(encoding="utf-8").splitlines()
    code = [line for line in lines if line.strip() and not line.strip().startswith("#")]
    assert code == CI_SCRIPT_CODE
