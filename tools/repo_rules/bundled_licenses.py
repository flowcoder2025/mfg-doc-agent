"""License texts for components that ship native code inside a dependency
(T-CON 4, plan 2 "public release" and 1 "PDF to image").

``RULES`` maps a locked package to the license files that must exist in the
repository while that package is in ``uv.lock``. ``pypdfium2`` (and its raw
binary package) bundles the PDFium binary, so its license text must be kept
under ``THIRD_PARTY_LICENSES/pdfium/``. ``pillow`` bundles native image
libraries, whose texts are in ``THIRD_PARTY_LICENSES/pillow/LICENSE``. ``pyyaml``
compiles libyaml into its native extension; both texts are in
``THIRD_PARTY_LICENSES/pyyaml/LICENSE``.

A license file counts when it is a regular file (not a link) at exactly that
path (letter case included, which matters on Linux), at least
``MIN_LICENSE_BYTES`` long, and containing every word in its rule's
``must_mention``.
"""

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.repo_rules.common import Violation

LOCK_FILE = "uv.lock"
MIN_LICENSE_BYTES = 200


@dataclass(frozen=True)
class LicenseRule:
    files: tuple[str, ...]
    must_mention: tuple[str, ...]


_PDFIUM = LicenseRule(("THIRD_PARTY_LICENSES/pdfium/LICENSE",), ("PDFium",))
# Pillow's wheels bundle native image libraries (libjpeg-turbo, libpng, zlib and
# others); the wheel's LICENSE file holds Pillow's license and theirs.
_PILLOW = LicenseRule(
    ("THIRD_PARTY_LICENSES/pillow/LICENSE",), ("Pillow", "libjpeg", "libpng", "zlib")
)
# PyYAML's wheels compile libyaml statically into the yaml/_yaml extension.
_PYYAML = LicenseRule(("THIRD_PARTY_LICENSES/pyyaml/LICENSE",), ("PyYAML", "libyaml"))
RULES: dict[str, LicenseRule] = {
    "pypdfium2": _PDFIUM,
    "pypdfium2-raw": _PDFIUM,
    "pillow": _PILLOW,
    "pyyaml": _PYYAML,
}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_packages(lock_text: str) -> set[str]:
    data = tomllib.loads(lock_text)
    packages = data.get("package", [])
    names: set[str] = set()
    if isinstance(packages, list):
        for pkg in packages:
            if isinstance(pkg, dict) and isinstance(pkg.get("name"), str):
                names.add(normalize(pkg["name"]))
    return names


def _exact_case(root: Path, rel: str) -> bool:
    current = root
    for part in PurePosixPath(rel).parts:
        try:
            entries = os.listdir(current)
        except OSError:
            return False
        if part not in entries:
            return False
        current = current / part
    return True


def _license_problem(root: Path, rel: str, rule: LicenseRule) -> str | None:
    path = root / rel
    if path.is_symlink():
        return "is a symbolic link"
    if not path.is_file() or not _exact_case(root, rel):
        return "is missing"
    data = path.read_bytes()
    if len(data) < MIN_LICENSE_BYTES:
        return f"is shorter than {MIN_LICENSE_BYTES} bytes"
    text = data.decode("utf-8", errors="replace")
    missing = [w for w in rule.must_mention if w.lower() not in text.lower()]
    if missing:
        return f"does not mention {missing}"
    return None


def check(root: Path, rules: dict[str, LicenseRule] | None = None) -> list[Violation]:
    lock = root / LOCK_FILE
    if not lock.is_file():
        return [Violation(LOCK_FILE, 0, "lock file is missing")]
    try:
        packages = locked_packages(lock.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return [Violation(LOCK_FILE, 0, f"lock file does not parse: {exc}")]
    found: list[Violation] = []
    for package, rule in sorted((rules if rules is not None else RULES).items()):
        if normalize(package) not in packages:
            continue
        for rel in rule.files:
            problem = _license_problem(root, rel, rule)
            if problem:
                found.append(Violation(rel, 0, f"license text required by {package} {problem}"))
    return found
