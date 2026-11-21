"""Shared pieces of the structure checks: the violation record, file listing and
import analysis."""

import ast
import os
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Pruned only at the top of the tree: git metadata and the project's virtual
# environment. A folder with one of these names deeper down is walked.
PRUNED_TOP_DIRS = frozenset({".git", ".venv"})
# Pruned anywhere: caches written by Python and the tools. They are git-ignored,
# so git's view does not contain them either.
PRUNED_CACHE_DIRS = frozenset({"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"})


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def _keep_dir(dirpath: str, name: str, root: Path) -> bool:
    if name in PRUNED_CACHE_DIRS:
        return False
    return not (name in PRUNED_TOP_DIRS and Path(dirpath) == root)


def git_files(root: Path) -> list[str] | None:
    """Tracked plus untracked-but-not-ignored files that exist, as posix paths
    relative to ``root``.

    Returns None when ``root`` is not the top of a git work tree or git cannot
    run (for example inside the CI container, which has no ``.git``).
    """
    try:
        top = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if top.returncode != 0:
        return None
    toplevel = os.fsdecode(top.stdout.strip())
    try:
        same = os.path.samefile(toplevel, root)
    except OSError:
        return None
    if not same:
        return None
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "-co", "--exclude-standard"],
        capture_output=True,
        check=True,
    )
    names = [os.fsdecode(raw) for raw in listed.stdout.split(b"\0") if raw]
    return sorted({n for n in names if (root / n).exists() or (root / n).is_symlink()})


def walk_files(root: Path) -> list[str]:
    """Every file under ``root`` (ignored ones included), pruning the top-level
    ``.git`` and ``.venv`` and tool caches anywhere."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if _keep_dir(dirpath, d, root))
        base = Path(dirpath)
        for name in filenames:
            found.append((base / name).relative_to(root).as_posix())
    return sorted(found)


def walk_dirs(root: Path) -> list[str]:
    """Every directory under ``root``, with the same pruning as ``walk_files``."""
    found: list[str] = []
    for dirpath, dirnames, _filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if _keep_dir(dirpath, d, root))
        base = Path(dirpath)
        for name in dirnames:
            found.append((base / name).relative_to(root).as_posix())
    return sorted(found)


def repo_files(root: Path) -> list[str]:
    """The repository's files: git's view when available, else a pruned walk."""
    listed = git_files(root)
    return listed if listed is not None else walk_files(root)


def all_files(root: Path) -> list[str]:
    """Union of git's view and a pruned walk, so ignored files are seen too."""
    return sorted(set(git_files(root) or []) | set(walk_files(root)))


def read_text(path: Path) -> str | None:
    """The file as UTF-8 text, or None for binary or undecodable files."""
    if path.is_symlink() or not path.is_file():
        return None
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# --- import analysis -------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    """A dotted name the module imports or uses, with its line.

    kind is one of:
      "import"          ``import a.b`` (``a.b``) or the module of ``from a.b import c``
      "import-name"     a name taken by ``from a.b import c`` (``a.b.c``)
      "use"             an attribute chain resolved through the import aliases
      "dynamic-import"  ``importlib.import_module``/``__import__`` with a constant
      "dynamic-unknown" the same with a name that is not a constant (name is "?")
    """

    name: str
    line: int
    kind: str


def module_name_for(path: Path, search_root: Path) -> str:
    rel = path.relative_to(search_root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_relative(module: str | None, level: int, current: str, is_package: bool) -> str:
    if level == 0:
        return module or ""
    package_parts = current.split(".") if is_package else current.split(".")[:-1]
    if level - 1 > 0:
        package_parts = package_parts[: len(package_parts) - (level - 1)]
    base = ".".join(package_parts)
    if module:
        return f"{base}.{module}" if base else module
    return base


def dotted(node: ast.expr) -> list[str] | None:
    """``a.b.c`` as ``["a", "b", "c"]``, or None when the chain does not start
    with a plain name."""
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return list(reversed(parts))
    return None


def import_aliases(tree: ast.AST, *, current: str = "", is_package: bool = False) -> dict[str, str]:
    """Local name to the dotted name it was imported as."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_relative(node.module, node.level, current, is_package)
            for alias in node.names:
                full = f"{base}.{alias.name}" if base else alias.name
                aliases[alias.asname or alias.name] = full
    return aliases


def resolve(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """The dotted name an expression refers to through import aliases, else None."""
    chain = dotted(node)
    if chain and chain[0] in aliases:
        return ".".join([aliases[chain[0]], *chain[1:]])
    return None


def references(tree: ast.AST, *, current: str = "", is_package: bool = False) -> list[Reference]:
    """Imports, dynamic imports, and attribute chains resolved through the
    module's import aliases.

    ``current`` is the module's dotted name, used to resolve relative imports.
    """
    aliases = import_aliases(tree, current=current, is_package=is_package)
    refs: list[Reference] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(Reference(alias.name, node.lineno, "import"))
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_relative(node.module, node.level, current, is_package)
            refs.append(Reference(base, node.lineno, "import"))
            for alias in node.names:
                full = f"{base}.{alias.name}" if base else alias.name
                refs.append(Reference(full, node.lineno, "import-name"))
        elif isinstance(node, ast.Call):
            func = dotted(node.func)
            if func and func[-1] in {"import_module", "__import__"}:
                first = node.args[0] if node.args else None
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    refs.append(Reference(first.value, node.lineno, "dynamic-import"))
                else:
                    refs.append(Reference("?", node.lineno, "dynamic-unknown"))
        if isinstance(node, ast.Attribute | ast.Name):
            resolved = resolve(node, aliases)
            if resolved is not None:
                refs.append(Reference(resolved, node.lineno, "use"))
    return refs


def matches(name: str, banned: str) -> bool:
    """True when ``name`` is ``banned`` or lies under it (``a.b`` covers ``a.b.c``)."""
    return name == banned or name.startswith(banned + ".")


def python_files(root: Path, rel_paths: Iterable[str]) -> Iterator[tuple[str, Path]]:
    for rel in rel_paths:
        if rel.endswith(".py"):
            yield rel, root / rel
