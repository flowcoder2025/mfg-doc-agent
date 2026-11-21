"""No answer files, case files or form definitions in the app repository
(T-CON 5, plan 3.1 and 3.2).

Forbidden anywhere (names compared case-insensitively; data suffixes are
``.yaml``, ``.yml`` and ``.json``):

* answer layers: a data file whose name has ``visible`` or ``expected`` as a
  word (``expected.yaml``, ``expected_v2.yml``, ``d1.expected.json``), or any
  data file inside a folder named ``visible`` or ``expected``,
* source layer and case files: ``source`` or ``case`` with a data suffix,
* form definitions: files ending in ``.form.yaml``, ``.form.yml`` or
  ``.form.json``, and data files inside a folder named ``forms``. A ``forms``
  folder that holds templates, static files, tests or a Python package is fine.
* symbolic links (a link could point into the bench repository).

The only exception is a file directly inside a scene folder of ``data/demo/``
(``data/demo/<scene>/<file>``), and ``data/demo/`` may hold at most
``MAX_DEMO_SCENES`` scene folders. ``vendor/`` is not an exception, but there
only the exact names and the form-definition suffixes count: the vendored
contract names its examples ``example_*`` and may name a schema
``expected.schema.json``, which this repository cannot rename.

Files are taken from git (tracked and untracked, not ignored) and from a walk of
the working tree (which also sees ignored files).
"""

import re
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import Violation, all_files, walk_dirs

DATA_SUFFIXES = (".yaml", ".yml", ".json")
ANSWER_WORDS = frozenset({"visible", "expected"})
EXACT_STEMS = frozenset({"visible", "expected", "source", "case"})
FORM_SUFFIXES = tuple(f".form{s}" for s in DATA_SUFFIXES)
ANSWER_DIR_NAMES = frozenset({"visible", "expected"})
FORM_DIR_NAMES = frozenset({"forms"})
DEMO_DIR = PurePosixPath("data/demo")
MAX_DEMO_SCENES = 6

_WORD_SPLIT = re.compile(r"[._\-\s]+")


def _in_demo_scene(p: PurePosixPath) -> bool:
    # data/demo/<scene>/<file>: exactly one folder level below data/demo.
    return p.is_relative_to(DEMO_DIR) and len(p.relative_to(DEMO_DIR).parts) == 2


def file_reason(rel: str) -> str | None:
    p = PurePosixPath(rel)
    name = p.name.lower()
    if name.endswith(FORM_SUFFIXES):
        return "form-definition file (*.form.yaml)"
    if not name.endswith(DATA_SUFFIXES):
        return None
    stem = name.rsplit(".", 1)[0]
    words = set(_WORD_SPLIT.split(stem))
    if stem in EXACT_STEMS:
        return f"answer, source or case file ({p.name})"
    if p.parts[:1] == ("vendor",):
        return None
    if words & ANSWER_WORDS:
        return f"answer-layer file ({p.name})"
    parents = {part.lower() for part in p.parts[:-1]}
    if parents & ANSWER_DIR_NAMES:
        return "data file inside an answer folder"
    if parents & FORM_DIR_NAMES:
        return "data file inside a forms folder (form definition)"
    return None


def check_paths(
    files: list[str], dirs: list[str], links: list[str] | None = None
) -> list[Violation]:
    found: list[Violation] = []
    all_dirs = set(dirs)
    for rel in files:
        p = PurePosixPath(rel)
        all_dirs.update(parent.as_posix() for parent in p.parents if parent.as_posix() != ".")
        reason = file_reason(rel)
        if reason and not _in_demo_scene(p):
            found.append(Violation(rel, 0, reason))
    for rel in links or []:
        found.append(Violation(rel, 0, "symbolic link"))
    scenes = sorted(
        d for d in all_dirs if PurePosixPath(d).parent == DEMO_DIR and PurePosixPath(d) != DEMO_DIR
    )
    if len(scenes) > MAX_DEMO_SCENES:
        found.append(
            Violation(
                DEMO_DIR.as_posix(),
                0,
                f"{len(scenes)} scene folders, at most {MAX_DEMO_SCENES} allowed: {scenes}",
            )
        )
    return found


def check_repo(root: Path) -> list[Violation]:
    files = all_files(root)
    dirs = walk_dirs(root)
    links = sorted({rel for rel in [*files, *dirs] if (root / rel).is_symlink()})
    return check_paths(files, dirs, links)
