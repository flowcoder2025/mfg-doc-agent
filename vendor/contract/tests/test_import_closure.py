"""The import closure of ``import mdcontract`` holds no file, clock, random, network or
process module (F11).

The application's reconcile module may import nothing that reaches a database, the
clock, randomness, the network or files, transitively. It uses the contract's enums
and shapes, so ``import mdcontract`` and the shape modules must stay inside a small
allow-list. The check walks the import statements of the package's sources (not
``sys.modules``, which the interpreter and pydantic fill on their own). Third-party
packages are not walked; only ``pydantic`` and ``typing_extensions`` are allowed.

This file is part of the contract folder so that a copy of the contract can run it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import mdcontract
import pytest

ALLOWED_EXTERNAL: frozenset[str] = frozenset(
    {
        "pydantic",
        "pydantic_core",
        "typing_extensions",
        "__future__",
        "abc",
        "collections",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "fractions",
        "functools",
        "hashlib",
        "itertools",
        "json",
        "math",
        "operator",
        "re",
        "typing",
        "unicodedata",
    }
)

FORBIDDEN_EXAMPLES: frozenset[str] = frozenset(
    {
        "pathlib",
        "os",
        "socket",
        "random",
        "subprocess",
        "sqlite3",
        "time",
        "uuid",
        "secrets",
        "urllib",
        "http",
        "sys",
        "io",
        "shutil",
        "tempfile",
    }
)

SHAPE_MODULES: tuple[str, ...] = (
    "enums",
    "_types",
    "extraction",
    "semantic",
    "world",
    "case",
    "reconcile_result",
    "run",
    "schema_lint",
)

CLOCK_CALLS: frozenset[str] = frozenset({"now", "today", "utcnow", "fromtimestamp"})


@dataclass
class Closure:
    modules: list[str] = field(default_factory=list)
    external: list[str] = field(default_factory=list)  # "<module>:<line>: <import>"
    clock_calls: list[str] = field(default_factory=list)


def _module_file(package_dir: Path, package: str, module: str) -> Path | None:
    if module == package:
        return package_dir / "__init__.py"
    if module.startswith(package + "."):
        rest = module[len(package) + 1 :].split(".")
        candidate = package_dir.joinpath(*rest[:-1], rest[-1] + ".py")
        return candidate if candidate.is_file() else None
    return None


def _imports(tree: ast.AST, current: str, package: str) -> list[tuple[int, str]]:
    """(line, absolute module) for every import, submodules of ``from x import y`` included."""
    found: list[tuple[int, str]] = []
    base = current if current == package else current.rsplit(".", 1)[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".")
                anchor = ".".join(parts[: len(parts) - (node.level - 1)])
                module = f"{anchor}.{node.module}" if node.module else anchor
            else:
                module = node.module or ""
            found.append((node.lineno, module))
            found.extend((node.lineno, f"{module}.{alias.name}") for alias in node.names)
    return found


def import_closure(package_dir: Path, package: str, roots: list[str]) -> Closure:
    """Walk the imports of ``roots`` (absolute module names) inside ``package``."""
    closure = Closure()
    todo = list(roots)
    seen: set[str] = set()
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        path = _module_file(package_dir, package, module)
        if path is None:
            continue
        closure.modules.append(module)
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in CLOCK_CALLS
            ):
                closure.clock_calls.append(f"{module}:{node.lineno}: .{node.func.attr}()")
        for line, target in _imports(tree, module, package):
            top = target.split(".")[0]
            if top == package:
                if _module_file(package_dir, package, target) is not None:
                    todo.append(target)
            elif target.split(".")[0] not in ALLOWED_EXTERNAL:
                # ``from x import y`` adds "x.y": report the module once, by its top name.
                entry = f"{module}:{line}: {top}"
                if entry not in closure.external:
                    closure.external.append(entry)
    closure.modules.sort()
    return closure


PACKAGE_DIR = Path(mdcontract.__file__).parent
ROOTS = ["mdcontract", *(f"mdcontract.{name}" for name in SHAPE_MODULES)]


def test_import_closure_is_inside_the_allow_list() -> None:
    closure = import_closure(PACKAGE_DIR, "mdcontract", ROOTS)
    assert closure.external == []
    assert closure.clock_calls == []


def test_closure_reaches_every_shape_module_and_no_file_module() -> None:
    closure = import_closure(PACKAGE_DIR, "mdcontract", ["mdcontract"])
    for name in SHAPE_MODULES:
        assert f"mdcontract.{name}" in closure.modules, name
    assert "mdcontract.layout" not in closure.modules
    assert "mdcontract.schemas" not in closure.modules


def test_forbidden_modules_are_not_allowed() -> None:
    assert ALLOWED_EXTERNAL.isdisjoint(FORBIDDEN_EXAMPLES)


def _package(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "fakepkg"
    root.mkdir()
    for name, text in files.items():
        (root / name).write_text(text, "utf-8")
    return root


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (  # a file module two steps down the chain
            {
                "__init__.py": "from .a import A\n",
                "a.py": "from .b import B\nA = 1\n",
                "b.py": "from pathlib import Path\nB = Path\n",
            },
            ["fakepkg.b:1: pathlib"],
        ),
        (  # an import inside a function still counts
            {"__init__.py": "def f():\n    import time\n    return time\n"},
            ["fakepkg:2: time"],
        ),
        (  # a submodule pulled in with "from . import name"
            {
                "__init__.py": "from . import io_part\n",
                "io_part.py": "import subprocess\n",
            },
            ["fakepkg.io_part:1: subprocess"],
        ),
        (  # an absolute import of the package's own submodule
            {
                "__init__.py": "import fakepkg.net\n",
                "net.py": "import socket\nimport os.path\n",
            },
            ["fakepkg.net:1: socket", "fakepkg.net:2: os"],
        ),
    ],
)
def test_planted_forbidden_import_is_caught(
    tmp_path: Path, files: dict[str, str], expected: list[str]
) -> None:
    root = _package(tmp_path, files)
    closure = import_closure(root, "fakepkg", ["fakepkg"])
    assert closure.external == expected


def test_planted_clock_call_is_caught(tmp_path: Path) -> None:
    root = _package(
        tmp_path,
        {"__init__.py": "import datetime\nSTAMP = datetime.datetime.now()\n"},
    )
    closure = import_closure(root, "fakepkg", ["fakepkg"])
    assert closure.external == []
    assert closure.clock_calls == ["fakepkg:2: .now()"]


def test_module_outside_the_closure_is_not_walked(tmp_path: Path) -> None:
    root = _package(
        tmp_path,
        {
            "__init__.py": "from .shapes import S\n",
            "shapes.py": "import json\nS = 1\n",
            "files.py": "from pathlib import Path\n",
        },
    )
    closure = import_closure(root, "fakepkg", ["fakepkg"])
    assert closure.external == []
    assert closure.modules == ["fakepkg", "fakepkg.shapes"]
