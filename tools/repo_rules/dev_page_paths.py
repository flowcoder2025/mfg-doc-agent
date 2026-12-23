"""The path shape of the development page images (``data/dev/``, WI-012).

Every file under ``data/dev/`` is ``data/dev/<code>/<clean|scan>/p<1-8>.png``, the code
being five lowercase letters or digits. A path says nothing else about a document, so
nothing else may be there: no ``.gitkeep`` or other suffix, no deeper or shallower file,
no symbolic link (to a file or to a folder, ``data/dev`` itself included).

The folder is walked on disk without skipping anything, so files git ignores are seen
too, and a folder that cannot be read is a violation. Not seen: an empty folder (git does
not keep one), and what is inside an image.
"""

import os
import re
from collections.abc import Callable
from pathlib import Path

from tools.repo_rules.common import Violation

DEV_DIR = "data/dev"
PAGE_PATH = re.compile(r"^[a-z0-9]{5}/(clean|scan)/p[1-8]\.png$")
SHAPE = f"{DEV_DIR}/<5 lowercase letters or digits>/<clean|scan>/p<1-8>.png"


def dev_files(root: Path, onerror: Callable[[OSError], None] | None = None) -> list[str]:
    """Every file and symbolic link under ``data/dev/``, relative to it. ``onerror`` gets the
    error of each folder that could not be read (``os.walk``)."""
    base = root / DEV_DIR
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base, onerror=onerror):
        folder = Path(dirpath)
        links = [name for name in dirnames if (folder / name).is_symlink()]
        found += [(folder / name).relative_to(base).as_posix() for name in [*filenames, *links]]
    return sorted(found)


def check_repo(root: Path) -> list[Violation]:
    base = root / DEV_DIR
    if base.is_symlink():
        return [Violation(DEV_DIR, 0, "symbolic link")]
    if not base.exists():
        return []
    found: list[Violation] = []

    def unread(error: OSError) -> None:
        path = Path(str(error.filename)).relative_to(root).as_posix()
        found.append(Violation(path, 0, f"cannot be read as a folder: {error.strerror}"))

    for rel in dev_files(root, unread):
        if (base / rel).is_symlink():
            found.append(Violation(f"{DEV_DIR}/{rel}", 0, "symbolic link"))
        elif PAGE_PATH.fullmatch(rel) is None:
            found.append(Violation(f"{DEV_DIR}/{rel}", 0, f"not of the form {SHAPE}"))
    return found
