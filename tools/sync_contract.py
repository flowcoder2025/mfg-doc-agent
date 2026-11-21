"""Copy the contract from the bench repository and pin it with a lock file.

Sync (replaces ``vendor/contract/`` with a byte copy of ``--src``)::

    uv run python tools/sync_contract.py --src <bench repo>/contract --source-commit <sha>

``--src`` must be inside a git work tree whose ``HEAD`` is ``--source-commit``,
and the folder must hold exactly the files committed there, byte for byte (no
edited, untracked or ignored-but-present files outside the excluded caches).
So the lock's ``source_commit`` always names the bytes that were copied.

Check the copy against the lock (copies nothing)::

    uv run python tools/sync_contract.py --check

Check copy, lock and source together, before merging a sync::

    uv run python tools/sync_contract.py --check --src <bench repo>/contract

The lock file ``vendor/contract.lock.json`` holds the bench commit, the contract
version from ``vendor/contract/pyproject.toml``, the sha256 of every copied
file, and ``tree_sha256``: the sha256 of the sorted lines
``<relative path>\\0<sha256>\\n`` joined together. Paths use ``/``, are NFC and
are sorted by code point. The JSON has sorted keys, two-space indent and a
final newline.

Both modes skip the same cache names (``EXCLUDED_DIRS``, ``EXCLUDED_FILES``,
``EXCLUDED_SUFFIXES``), so caches created by installing or importing the
vendored package do not count as changes. Python source inside those folders,
and ``.pyc`` files outside ``__pycache__``, are reported instead of skipped. A
contract that commits a file under an excluded name is refused, since the copy
would silently drop it.

Exit codes: 0 in sync, 1 mismatch or failed sync, 2 usage error.

Standard library only, so it runs before the environment has the contract.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = Path("vendor") / "contract"
LOCK_FILE = Path("vendor") / "contract.lock.json"
LOCK_SCHEMA = 1

EXCLUDED_DIRS = frozenset(
    {"__pycache__", ".venv", "build", "dist", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
)
EXCLUDED_DIR_SUFFIXES = (".egg-info",)
EXCLUDED_FILES = frozenset({".DS_Store"})
EXCLUDED_SUFFIXES = (".pyc",)
SOURCE_SUFFIXES = (".py", ".pyi")

_COMMIT = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


class SyncError(Exception):
    pass


def _excluded_dir(name: str) -> bool:
    return name in EXCLUDED_DIRS or name.endswith(EXCLUDED_DIR_SUFFIXES)


def _excluded_file(name: str) -> bool:
    return name in EXCLUDED_FILES or name.endswith(EXCLUDED_SUFFIXES)


def is_excluded(rel: str) -> bool:
    p = PurePosixPath(rel)
    return any(_excluded_dir(part) for part in p.parts[:-1]) or _excluded_file(p.name)


def _scan(base: Path) -> tuple[list[str], list[str]]:
    """(kept files, hidden files) under ``base``. Hidden files are Python source
    inside an excluded folder and ``.pyc`` files outside ``__pycache__``.

    Symbolic links and names that are not NFC are refused.
    """
    kept: list[str] = []
    hidden: list[str] = []
    stack = [base]
    while stack:
        current = stack.pop()
        for entry in sorted(current.iterdir()):
            rel = entry.relative_to(base).as_posix()
            if entry.is_symlink():
                raise SyncError(f"symbolic link not allowed: {rel}")
            if not unicodedata.is_normalized("NFC", entry.name):
                raise SyncError(f"file name is not NFC: {rel}")
            if entry.is_dir():
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            if not is_excluded(rel):
                kept.append(rel)
                continue
            parent = PurePosixPath(rel).parent.name
            if entry.name.endswith(SOURCE_SUFFIXES) or (
                entry.name.endswith(".pyc") and parent != "__pycache__"
            ):
                hidden.append(rel)
    return sorted(kept), sorted(hidden)


def contract_files(base: Path) -> list[str]:
    """Relative posix paths of the files under ``base`` after exclusions, sorted."""
    return _scan(base)[0]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_sha256(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(f"{rel}\0{files[rel]}\n".encode())
    return h.hexdigest()


def contract_version(base: Path) -> str:
    pyproject = base / "pyproject.toml"
    if not pyproject.is_file():
        raise SyncError("contract has no pyproject.toml")
    with pyproject.open("rb") as f:
        version = tomllib.load(f).get("project", {}).get("version")
    if not isinstance(version, str) or not version:
        raise SyncError("contract pyproject.toml has no [project].version")
    return version


def hash_tree(base: Path) -> dict[str, str]:
    return {rel: sha256_file(base / rel) for rel in contract_files(base)}


# --- source provenance ---------------------------------------------------------


def _git(cwd: Path, *args: str) -> bytes:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False)
    except OSError as exc:
        raise SyncError(f"cannot run git: {exc}") from exc
    if done.returncode != 0:
        msg = done.stderr.decode(errors="replace").strip()
        raise SyncError(f"git {' '.join(args)} failed: {msg}")
    return done.stdout


def _blob_id(data: bytes, object_format: str) -> str:
    header = f"blob {len(data)}\0".encode()
    h = hashlib.sha256() if object_format == "sha256" else hashlib.sha1()
    h.update(header + data)
    return h.hexdigest()


def verify_source(src: Path, source_commit: str) -> None:
    """Raise SyncError unless ``src`` holds exactly the files committed under it
    at ``source_commit``, which must be the work tree's HEAD."""
    if not _COMMIT.match(source_commit):
        raise SyncError("--source-commit must be a full lowercase hex commit id")
    if not src.is_dir():
        raise SyncError(f"source folder does not exist: {src}")
    # Every git call runs inside src, and ls-tree lists the subtree under the
    # current directory with paths relative to it, so no path string is ever
    # compared with git's spelling of it (which may differ in Unicode form).
    _git(src, "rev-parse", "--show-toplevel")  # fails outside a work tree
    head = _git(src, "rev-parse", "HEAD").decode().strip()
    if head != source_commit:
        raise SyncError(f"source HEAD is {head}, not --source-commit {source_commit}")
    object_format = _git(src, "rev-parse", "--show-object-format").decode().strip() or "sha1"
    listing = _git(src, "ls-tree", "-r", "-z", "HEAD")
    committed: dict[str, str] = {}
    problems: list[str] = []
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        meta, path_bytes = raw.split(b"\t", 1)
        mode, kind, blob = meta.decode().split()
        rel = os.fsdecode(path_bytes)
        if kind != "blob" or mode == "120000":
            problems.append(f"committed {kind} {mode} is not a plain file: {rel}")
            continue
        if is_excluded(rel):
            problems.append(f"committed file under an excluded name would be dropped: {rel}")
            continue
        committed[rel] = blob
    on_disk = set(contract_files(src))
    for rel in sorted(on_disk - committed.keys()):
        problems.append(f"not committed at {source_commit[:12]}: {rel}")
    for rel in sorted(committed.keys() - on_disk):
        problems.append(f"committed but missing from the folder: {rel}")
    for rel in sorted(on_disk & committed.keys()):
        if _blob_id((src / rel).read_bytes(), object_format) != committed[rel]:
            problems.append(f"differs from the committed bytes: {rel}")
    if problems:
        raise SyncError("source is not the clean commit:\n  " + "\n  ".join(problems))


# --- sync ------------------------------------------------------------------------


def render_lock(source_commit: str, version: str, files: dict[str, str]) -> str:
    lock = {
        "schema": LOCK_SCHEMA,
        "source_commit": source_commit,
        "contract_version": version,
        "files": files,
        "tree_sha256": tree_sha256(files),
    }
    return json.dumps(lock, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _inside(path: Path, folder: Path) -> bool:
    """True when ``path`` is ``folder`` or lies under it, compared by file
    identity rather than by spelling."""
    if not folder.exists():
        return False
    return any(p.exists() and os.path.samefile(p, folder) for p in [path, *path.parents])


def sync(src: Path, root: Path, source_commit: str) -> dict[str, str]:
    """Replace ``<root>/vendor/contract`` with a copy of ``src`` and write the lock."""
    src = src.resolve()
    dest = (root / VENDOR_DIR).resolve()
    if _inside(src, dest) or _inside(dest, src) or _inside(dest.parent, src):
        raise SyncError("source and destination folders overlap")
    verify_source(src, source_commit)
    files = contract_files(src)
    version = contract_version(src)
    if (root / VENDOR_DIR).is_symlink():
        (root / VENDOR_DIR).unlink()
    elif dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for rel in files:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, target)
    hashes = hash_tree(dest)
    if hashes.keys() != set(files):
        raise SyncError("copied files differ from the source listing")
    lock_path = root / LOCK_FILE
    with lock_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(render_lock(source_commit, version, hashes))
    return hashes


# --- check -----------------------------------------------------------------------


@dataclass
class CheckResult:
    problems: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.problems or self.missing or self.extra or self.changed)

    def lines(self) -> list[str]:
        out = list(self.problems)
        out += [f"missing: {p}" for p in self.missing]
        out += [f"extra: {p}" for p in self.extra]
        out += [f"changed: {p}" for p in self.changed]
        return out


def _read_lock(lock_path: Path, result: CheckResult) -> dict[str, object] | None:
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        result.problems.append(f"lock file is not valid JSON: {exc}")
        return None
    if not isinstance(lock, dict):
        result.problems.append("lock file is not a JSON object")
        return None
    return lock


def check(root: Path, src: Path | None = None) -> CheckResult:
    """Compare ``<root>/vendor/contract`` with the lock file, and with ``src``
    (the bench repository's contract folder at the locked commit) when given."""
    result = CheckResult()
    dest = root / VENDOR_DIR
    lock_path = root / LOCK_FILE
    if not lock_path.is_file():
        result.problems.append(f"lock file is missing: {LOCK_FILE.as_posix()}")
    if dest.is_symlink():
        result.problems.append(f"vendored contract is a symbolic link: {VENDOR_DIR.as_posix()}")
    elif not dest.is_dir():
        result.problems.append(f"vendored contract is missing: {VENDOR_DIR.as_posix()}/")
    if result.problems:
        return result

    lock = _read_lock(lock_path, result)
    if lock is None:
        return result
    files = lock.get("files")
    if lock.get("schema") != LOCK_SCHEMA or not isinstance(files, dict):
        result.problems.append("lock file has an unknown schema")
        return result
    locked: dict[str, str] = {str(k): str(v) for k, v in files.items()}
    if lock.get("tree_sha256") != tree_sha256(locked):
        result.problems.append("lock file tree_sha256 does not match its files")
    commit = lock.get("source_commit")
    if not isinstance(commit, str) or not _COMMIT.match(commit):
        result.problems.append("lock file source_commit is not a full commit id")

    try:
        kept, hidden = _scan(dest)
    except SyncError as exc:
        result.problems.append(str(exc))
        return result
    result.problems += [f"hidden in an excluded name: {rel}" for rel in hidden]
    current = {rel: sha256_file(dest / rel) for rel in kept}
    result.missing = sorted(set(locked) - set(current))
    result.extra = sorted(set(current) - set(locked))
    result.changed = sorted(p for p in set(locked) & set(current) if locked[p] != current[p])
    try:
        version = contract_version(dest)
    except SyncError as exc:
        result.problems.append(str(exc))
    else:
        if version != lock.get("contract_version"):
            result.problems.append(
                f"contract_version {lock.get('contract_version')!r} != pyproject {version!r}"
            )

    if src is not None and isinstance(commit, str):
        try:
            verify_source(src.resolve(), commit)
            source_hashes = hash_tree(src.resolve())
        except SyncError as exc:
            result.problems.append(f"source: {exc}")
        else:
            if source_hashes != locked:
                differ = sorted(set(source_hashes.items()) ^ set(locked.items()))
                names = sorted({rel for rel, _ in differ})
                result.problems.append(f"source differs from the lock: {names}")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync or check the vendored contract.")
    parser.add_argument("--src", type=Path, help="the bench repository's contract folder")
    parser.add_argument("--source-commit", help="the bench repository commit of --src")
    parser.add_argument("--check", action="store_true", help="only compare, copy nothing")
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, help="app repository root (default: this repo)"
    )
    args = parser.parse_args(argv)
    root: Path = args.root

    if args.check:
        if args.source_commit:
            parser.error("--check takes the commit from the lock file, not --source-commit")
        result = check(root, args.src)
        for line in result.lines():
            print(line)
        scope = "copy, lock and source" if args.src else "copy and lock"
        print(f"contract check ({scope}): " + ("ok" if result.ok else "FAILED"))
        return 0 if result.ok else 1

    if not args.src or not args.source_commit:
        parser.error("--src and --source-commit are required (or use --check)")
    try:
        hashes = sync(args.src, root, args.source_commit)
    except SyncError as exc:
        print(f"contract sync failed: {exc}", file=sys.stderr)
        return 1
    print(f"synced {len(hashes)} files into {VENDOR_DIR.as_posix()}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
