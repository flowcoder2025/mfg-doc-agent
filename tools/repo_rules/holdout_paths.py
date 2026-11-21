"""No holdout pack, and no path to it, in the repository (T-GEN 9, plan 3.1).

The word is ``holdout`` (also ``hold_out``, ``hold-out``), case-insensitive.

* Names: no file or folder of the repository has the word in its path, whatever
  the file type (documentation and images included).
* Contents: every file that reads as UTF-8 text is scanned, except
  documentation (``DOC_SUFFIXES``, as T-GEN 9 says). In files this repository
  owns, any occurrence is a violation; the app has no reason to name the pack.
  Under ``vendor/`` only path-shaped occurrences count (a run of non-space,
  non-quote characters with the word and a ``/`` or ``\\``): the vendored
  contract is a byte copy this repository cannot edit and may use the word as a
  plain value.
* A file that does not read as UTF-8 text and is not a known binary type
  (``BINARY_SUFFIXES``: images, PDFs, fonts) is a violation, so a file in
  another encoding or an archive cannot hide a path.

This check's own module and its test are excluded (``SELF_FILES``): they must
contain the word to look for it.
"""

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import Violation, read_text, repo_files

WORD = r"hold[_-]?out"

DOC_SUFFIXES = frozenset({".md", ".rst"})
BINARY_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tif",
        ".tiff",
        ".pdf",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
    }
)
SELF_FILES = frozenset(
    {"tools/repo_rules/holdout_paths.py", "tests/structure/test_holdout_paths.py"}
)

_ANY = re.compile(WORD, re.IGNORECASE)
_PATH_TOKEN = re.compile(r"[^\s\"'`]*" + WORD + r"[^\s\"'`]*", re.IGNORECASE)


def check_name(rel: str) -> list[Violation]:
    if _ANY.search(rel):
        return [Violation(rel, 0, "holdout in a file or folder name")]
    return []


def check_text(text: str, rel: str, *, path_form_only: bool) -> list[Violation]:
    found: list[Violation] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if path_form_only:
            hits = [m.group(0) for m in _PATH_TOKEN.finditer(line)]
            hits = [h for h in hits if "/" in h or "\\" in h]
        else:
            hits = [m.group(0) for m in _ANY.finditer(line)]
        if hits:
            found.append(Violation(rel, lineno, f"holdout reference: {hits}"))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel in SELF_FILES:
            continue
        found.extend(check_name(rel))
        p = PurePosixPath(rel)
        suffix = p.suffix.lower()
        if suffix in DOC_SUFFIXES:
            continue
        path = root / rel
        if path.is_symlink() or not path.is_file():
            continue
        text = read_text(path)
        if text is None:
            if suffix not in BINARY_SUFFIXES:
                found.append(Violation(rel, 0, "not UTF-8 text and not a known binary type"))
            continue
        vendored = p.parts[:1] == ("vendor",)
        found.extend(check_text(text, rel, path_form_only=vendored))
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
