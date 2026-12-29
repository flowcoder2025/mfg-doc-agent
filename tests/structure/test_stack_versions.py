"""The "Locked" column of ``docs/STACK.md`` against ``uv.lock`` (docs/CHECKS.md)."""

import re
import tomllib
from typing import Final

import pytest

from tools.repo_rules.common import REPO_ROOT

# The rows of what uv.lock holds no package of, as the table names them.
NOT_IN_THE_LOCK: Final = frozenset({"Python", "uv", "build backend"})
HEADING: Final = "| Component | Bound in `pyproject.toml` | Locked | Notes |"
LOCK: Final = """
[[package]]
name = "one"
version = "1.0"
[[package]]
name = "two-more"
version = "2.0"
[[package]]
name = "forked"
version = "3.0"
[[package]]
name = "forked"
version = "3.1"
"""


def problems(document: str, lock: str) -> list[str]:
    """What the table says otherwise than the lock, and the rows that cannot be compared."""
    locked: dict[str, set[str]] = {}
    for package in tomllib.loads(lock)["package"]:
        locked.setdefault(package["name"], set()).add(package.get("version", ""))
    _, heading, rest = document.partition(HEADING + "\n")
    if not heading:
        return ["no table"]
    found: list[str] = []
    seen: set[str] = set()
    for row in rest.split("\n\n")[0].splitlines()[1:]:
        component, bound, says, *_ = (cell.strip() for cell in row.strip("|").split("|"))
        if component in NOT_IN_THE_LOCK:
            seen.add(component)
            continue
        names = component.split(", ")
        versions = re.findall(r"`==([^`]+)`", bound) if says == "the same" else says.split(", ")
        if len(names) != len(versions):
            found.append(f"{component}: {len(names)} names, {len(versions)} versions")
            continue
        for name, version in zip(names, versions, strict=True):
            have = locked.get(re.sub(r"[-_.]+", "-", name).lower())
            if have is None:
                found.append(f"{name}: not in uv.lock")
            elif have != {version}:
                found.append(f"{name}: {version} is not the locked {', '.join(sorted(have))}")
    return found + [f"{name}: no row" for name in sorted(NOT_IN_THE_LOCK - seen)]


def test_the_table_has_the_locked_versions() -> None:
    document = (REPO_ROOT / "docs" / "STACK.md").read_text(encoding="utf-8")
    assert problems(document, (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ("| One | `>=1` | 1.0 | |", []),
        ("| One, two_more | `==1.0`, `==2.0`, extra `x` | the same | |", []),
        ("| One | `>=1` | 0.9 | |", ["One: 0.9 is not the locked 1.0"]),
        (
            "| One, two_more | `==1.0`, `==2.1` | the same | |",
            ["two_more: 2.1 is not the locked 2.0"],
        ),
        ("| One, two_more | `==1.0` | the same | |", ["One, two_more: 2 names, 1 versions"]),
        ("| Forked | | 3.1 | |", ["Forked: 3.1 is not the locked 3.0, 3.1"]),
        ("| Three | | 1.0 | |", ["Three: not in uv.lock"]),
        ("| One | `>=1` | | |", ["One:  is not the locked 1.0"]),
    ],
)
def test_a_planted_row(row: str, expected: list[str]) -> None:
    others = "\n".join(f"| {name} | | 0 | |" for name in sorted(NOT_IN_THE_LOCK))
    document = f"# Stack\n\n{HEADING}\n|---|---|---|---|\n{others}\n{row}\n\nAfter.\n"
    assert problems(document, LOCK) == expected


def test_a_document_without_the_table_or_a_listed_row_is_caught() -> None:
    assert problems("# Stack\n", LOCK) == ["no table"]
    assert problems(f"{HEADING}\n|---|---|---|---|\n| Python | | 3 | |\n", LOCK) == [
        "build backend: no row",
        "uv: no row",
    ]
