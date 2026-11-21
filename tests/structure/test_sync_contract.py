"""The contract sync command on a fake contract in a temporary git repository
(plan 3.1, T-CON 5)."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Literal

import pytest

from tools import sync_contract as sc
from tools.repo_rules.common import REPO_ROOT

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

FILES = {
    "pyproject.toml": '[project]\nname = "mdcontract"\nversion = "0.1.0"\n',
    "mdcontract/__init__.py": '"""contract"""\n',
    "mdcontract/py.typed": "",
    "schemas/extraction.schema.json": '{"type": "object"}\n',
    "FIELDS.md": "# fields\n",
    "RULES.md": "# rules\r\n",  # CRLF bytes must survive the copy
    "examples/example_ok.json": "{}\n",
    "examples/한글_예시.json": "{}\n",
}
CACHES = [
    "mdcontract/__pycache__/x.cpython-312.pyc",
    ".venv/lib/x.txt",
    "mdcontract.egg-info/PKG-INFO",
    ".mypy_cache/x",
    ".ruff_cache/x",
    ".pytest_cache/x",
    ".DS_Store",
    "examples/.DS_Store",
]
EXPECTED = sorted(FILES)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "core.autocrlf=false",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def make_bench(base: Path) -> tuple[Path, str]:
    """A bench-like repository with a committed contract folder; returns the
    contract folder and the commit id."""
    repo = base / "bench"
    src = repo / "contract"
    for rel, text in FILES.items():
        p = src / unicodedata.normalize("NFC", rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
    (repo / "README.md").write_text("bench\n", encoding="utf-8")
    (repo / ".gitignore").write_text(
        "__pycache__/\n.venv/\n*.egg-info/\n.mypy_cache/\n.ruff_cache/\n.pytest_cache/\n.DS_Store\n",
        encoding="utf-8",
    )
    git(base, "init", "-q", str(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "contract")
    for rel in CACHES:
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"cache")
    return src, git(repo, "rev-parse", "HEAD")


def commit_all(src: Path, message: str) -> str:
    repo = src.parent
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def app_root(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    (root / "vendor").mkdir(parents=True)
    return root


def lock_of(root: Path) -> dict[str, object]:
    data = json.loads((root / "vendor" / "contract.lock.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --- sync and lock -----------------------------------------------------------------


def test_sync_copies_bytes_and_writes_lock(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    dest = app_root / "vendor" / "contract"
    assert sc.contract_files(dest) == EXPECTED
    for rel in EXPECTED:
        assert (dest / rel).read_bytes() == (src / rel).read_bytes()

    lock_text = (app_root / "vendor" / "contract.lock.json").read_text(encoding="utf-8")
    assert lock_text.endswith("}\n")
    lock = json.loads(lock_text)
    assert list(lock) == sorted(lock)
    assert lock["schema"] == 1
    assert lock["source_commit"] == commit
    assert lock["contract_version"] == "0.1.0"
    assert sorted(lock["files"]) == EXPECTED
    for rel in EXPECTED:
        assert lock["files"][rel] == hashlib.sha256((src / rel).read_bytes()).hexdigest()
    joined = "".join(f"{rel}\0{lock['files'][rel]}\n" for rel in sorted(lock["files"]))
    assert lock["tree_sha256"] == hashlib.sha256(joined.encode("utf-8")).hexdigest()
    assert sc.check(app_root).ok
    assert sc.check(app_root, src).ok


def test_sync_is_deterministic(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    lock_path = app_root / "vendor" / "contract.lock.json"
    sc.sync(src, app_root, commit)
    first = lock_path.read_bytes()
    sc.sync(src, app_root, commit)
    assert lock_path.read_bytes() == first


def test_sync_empties_destination_first(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    stale = app_root / "vendor" / "contract" / "old" / "gone.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("x = 1\n", encoding="utf-8")
    sc.sync(src, app_root, commit)
    assert not (app_root / "vendor" / "contract" / "old").exists()


def test_new_commit_changes_only_source_commit(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    first = lock_of(app_root)
    git(src.parent, "commit", "-q", "--allow-empty", "-m", "empty")
    second_commit = git(src.parent, "rev-parse", "HEAD")
    sc.sync(src, app_root, second_commit)
    second = lock_of(app_root)
    assert second["source_commit"] == second_commit
    assert {k: v for k, v in first.items() if k != "source_commit"} == {
        k: v for k, v in second.items() if k != "source_commit"
    }


# --- provenance (review 10) ---------------------------------------------------------


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_sync_under_a_hangul_folder(tmp_path: Path, form: Literal["NFC", "NFD"]) -> None:
    """git may spell the folder in another Unicode form than the path given."""
    parent = tmp_path / unicodedata.normalize(form, "한글폴더")
    parent.mkdir()
    src, commit = make_bench(parent)
    spelled = Path(unicodedata.normalize(form, str(src)))
    root = parent / "app"
    (root / "vendor").mkdir(parents=True)
    sc.sync(spelled, root, commit)
    assert sc.check(root, spelled).ok
    (src / "untracked.md").write_text("x\n", encoding="utf-8")
    with pytest.raises(sc.SyncError, match="not committed"):
        sc.sync(spelled, root, commit)


def test_sync_refuses_a_plain_folder(tmp_path: Path, app_root: Path) -> None:
    """R10: a copy edited by hand, outside git, with a made-up commit id."""
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    edited = tmp_path / "edited"
    shutil.copytree(app_root / "vendor" / "contract", edited)
    (edited / "RULES.md").write_text("rules, edited by hand\n", encoding="utf-8")
    with pytest.raises(sc.SyncError, match="git"):
        sc.sync(edited, app_root, "a" * 40)
    assert (app_root / "vendor" / "contract" / "RULES.md").read_bytes() == b"# rules\r\n"


def test_sync_refuses_wrong_commit(tmp_path: Path, app_root: Path) -> None:
    src, _commit = make_bench(tmp_path)
    with pytest.raises(sc.SyncError, match="HEAD"):
        sc.sync(src, app_root, "a" * 40)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: (s / "RULES.md").write_text("edited\n", encoding="utf-8"), "differs"),
        (lambda s: (s / "mdcontract" / "new.py").write_text("X = 1\n"), "not committed"),
        (lambda s: (s / "FIELDS.md").unlink(), "missing from the folder"),
        (lambda s: (s / "notes.log").write_text("x\n"), "not committed"),
    ],
)
def test_sync_refuses_unclean_source(
    tmp_path: Path, app_root: Path, change: object, message: str
) -> None:
    src, commit = make_bench(tmp_path)
    assert callable(change)
    change(src)
    with pytest.raises(sc.SyncError, match=message):
        sc.sync(src, app_root, commit)


def test_sync_refuses_ignored_but_present_file(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    (src.parent / ".gitignore").write_text("*.local\n__pycache__/\n.DS_Store\n", encoding="utf-8")
    commit = commit_all(src, "ignore")
    (src / "secret.local").write_text("x\n", encoding="utf-8")
    with pytest.raises(sc.SyncError, match="not committed"):
        sc.sync(src, app_root, commit)


def test_sync_refuses_committed_file_under_excluded_name(tmp_path: Path, app_root: Path) -> None:
    src, _commit = make_bench(tmp_path)
    (src / "mdcontract" / "build").mkdir()
    (src / "mdcontract" / "build" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    commit = commit_all(src, "build folder")
    with pytest.raises(sc.SyncError, match="excluded name"):
        sc.sync(src, app_root, commit)


def test_sync_refuses_non_nfc_names(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    nfd = unicodedata.normalize("NFD", "예시.json")
    try:
        (src / "examples" / nfd).write_text("{}\n", encoding="utf-8")
    except OSError:
        pytest.skip("file system normalizes names")
    if not any(not unicodedata.is_normalized("NFC", p.name) for p in (src / "examples").iterdir()):
        pytest.skip("file system stored the name as NFC")
    with pytest.raises(sc.SyncError, match="NFC"):
        sc.sync(src, app_root, commit)


def test_check_with_source_sees_a_different_source(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    (src / "RULES.md").write_text("changed\n", encoding="utf-8")
    commit_all(src, "change rules")
    result = sc.check(app_root, src)
    assert not result.ok
    assert any("source" in p for p in result.problems)


def test_check_with_source_sees_a_forged_commit(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    lock_path = app_root / "vendor" / "contract.lock.json"
    lock = lock_of(app_root)
    lock["source_commit"] = "b" * 40
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    assert sc.check(app_root).ok  # the copy still matches its lock ...
    assert not sc.check(app_root, src).ok  # ... but not the source


# --- the copy against the lock ------------------------------------------------------


@pytest.fixture
def synced(tmp_path: Path, app_root: Path) -> Path:
    src, commit = make_bench(tmp_path)
    sc.sync(src, app_root, commit)
    return app_root


def test_check_detects_changed_file(synced: Path) -> None:
    target = synced / "vendor" / "contract" / "RULES.md"
    target.write_bytes(target.read_bytes() + b" ")
    assert sc.check(synced).changed == ["RULES.md"]


def test_check_detects_added_file(synced: Path) -> None:
    (synced / "vendor" / "contract" / "examples" / "example_new.json").write_text("{}\n")
    assert sc.check(synced).extra == ["examples/example_new.json"]


def test_check_detects_removed_file(synced: Path) -> None:
    (synced / "vendor" / "contract" / "FIELDS.md").unlink()
    assert sc.check(synced).missing == ["FIELDS.md"]


def test_check_ignores_caches_created_after_sync(synced: Path) -> None:
    dest = synced / "vendor" / "contract"
    (dest / "mdcontract" / "__pycache__").mkdir()
    (dest / "mdcontract" / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\0")
    (dest / "mdcontract.egg-info").mkdir()
    (dest / "mdcontract.egg-info" / "PKG-INFO").write_text("x")
    (dest / ".DS_Store").write_bytes(b"\0")
    assert sc.check(synced).ok


@pytest.mark.parametrize(
    "rel",
    [
        "mdcontract/build/__init__.py",
        "dist/evil.py",
        "mdcontract/__pycache__/evil.py",
        "x.egg-info/evil.py",
        ".venv/evil.py",
        "mdcontract/evil.pyc",
    ],
)
def test_check_finds_code_hidden_in_excluded_names(synced: Path, rel: str) -> None:
    p = synced / "vendor" / "contract" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"import os\n")
    result = sc.check(synced)
    assert any("hidden" in line for line in result.problems), result.lines()


def test_check_refuses_symlinked_copy(synced: Path, tmp_path: Path) -> None:
    dest = synced / "vendor" / "contract"
    moved = tmp_path / "moved"
    dest.rename(moved)
    os.symlink(moved, dest)
    assert not sc.check(synced).ok


def test_check_detects_edited_lock(synced: Path) -> None:
    lock_path = synced / "vendor" / "contract.lock.json"
    lock = lock_of(synced)
    files = lock["files"]
    assert isinstance(files, dict)
    files["FIELDS.md"] = "0" * 64
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    result = sc.check(synced)
    assert "tree_sha256" in " ".join(result.problems)
    assert result.changed == ["FIELDS.md"]


def test_check_reports_broken_lock(synced: Path) -> None:
    (synced / "vendor" / "contract.lock.json").write_text("not json", encoding="utf-8")
    result = sc.check(synced)
    assert any("not valid JSON" in p for p in result.problems)


def test_check_detects_version_change(synced: Path) -> None:
    lock_path = synced / "vendor" / "contract.lock.json"
    lock = lock_of(synced)
    lock["contract_version"] = "9.9.9"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    assert any("contract_version" in p for p in sc.check(synced).problems)


def test_check_fails_without_copy_or_lock(app_root: Path) -> None:
    result = sc.check(app_root)
    assert not result.ok
    assert any("missing" in p for p in result.problems)


@pytest.mark.parametrize("commit", ["", "abc123", "A" * 40, "a" * 41, "g" * 40])
def test_sync_rejects_bad_commit(tmp_path: Path, app_root: Path, commit: str) -> None:
    src, _commit = make_bench(tmp_path)
    with pytest.raises(sc.SyncError):
        sc.sync(src, app_root, commit)


def test_sync_rejects_symlink(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    (src / "link.md").symlink_to(src / "FIELDS.md")
    with pytest.raises(sc.SyncError, match="symbolic link"):
        sc.sync(src, app_root, commit)


def test_sync_requires_contract_version(tmp_path: Path, app_root: Path) -> None:
    src, _commit = make_bench(tmp_path)
    (src / "pyproject.toml").write_text('[project]\nname = "mdcontract"\n', encoding="utf-8")
    commit = commit_all(src, "no version")
    with pytest.raises(sc.SyncError, match="version"):
        sc.sync(src, app_root, commit)


# --- command line ------------------------------------------------------------------


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "sync_contract.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_round_trip(tmp_path: Path, app_root: Path) -> None:
    src, commit = make_bench(tmp_path)
    synced = run_cli("--src", str(src), "--source-commit", commit, "--root", str(app_root))
    assert synced.returncode == 0, synced.stderr
    checked = run_cli("--check", "--root", str(app_root))
    assert checked.returncode == 0, checked.stdout
    with_source = run_cli("--check", "--src", str(src), "--root", str(app_root))
    assert with_source.returncode == 0, with_source.stdout
    assert "copy, lock and source" in with_source.stdout
    (app_root / "vendor" / "contract" / "FIELDS.md").write_text("changed\n", encoding="utf-8")
    failed = run_cli("--check", "--root", str(app_root))
    assert failed.returncode == 1
    assert "changed: FIELDS.md" in failed.stdout


def test_cli_requires_src(app_root: Path) -> None:
    result = run_cli("--source-commit", "a" * 40, "--root", str(app_root))
    assert result.returncode == 2
    assert not (app_root / "vendor" / "contract.lock.json").exists()
