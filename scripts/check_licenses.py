"""Fail when a dependency is under AGPL, GPL or SSPL (T-CON 4).

Run with ``uv run python scripts/check_licenses.py``. It reads the license
metadata of every distribution installed in the running environment (or in the
folders given with ``--path``) and sorts each into one of three verdicts:

forbidden  the license is AGPL, GPL or SSPL with no other choice. LGPL is not
           GPL. Always fails; the allowlist cannot clear it.
ok         the license is known and not forbidden.
unknown    no usable metadata, an unrecognised license, or signals that
           disagree. Fails unless the allowlist names the distribution and its
           exact version with a reason.

How the verdict is reached:

1. ``License-Expression`` (PEP 639) when present: parsed as an SPDX expression.
   ``A OR B`` is forbidden only when every choice is; ``A AND B`` is forbidden
   when any part is; ``A WITH exception`` is judged by ``A``, except that a
   forbidden ``A`` with an exception becomes unknown (its text has to be read).
2. Otherwise the ``License`` field and the ``License ::`` classifiers give
   signals, and all of them count. A ``License`` field that is a short SPDX
   expression is parsed as in 1. Free text gives every signal it contains: a
   forbidden word (GPL, AGPL, SSPL) anywhere outside an LGPL mention, an LGPL
   mention, restrictive wording (proprietary, Commons Clause, non-commercial),
   and, in a one-line text only, a permissive word (MIT, BSD, Apache). A text
   of more than one line never gives ok on permissive words alone.
   Forbidden signals with no permissive one give forbidden; permissive signals
   alone give ok; anything else is unknown.

Every package in ``uv.lock`` must be judged. A locked package that is not
installed here (a platform marker or an extra keeps it out) must be listed under
``[[not_installed]]`` in the allowlist file with its exact version, the license
read from its metadata as an SPDX expression (judged like 1 and required to be
ok) and a reason. Where such a package is installed, it is judged from its own
metadata and the entry is not used. An entry of either list whose name and
version are not in ``uv.lock`` fails, so the result does not depend on the
platform the check runs on.

First-party code is skipped, since it is not a dependency: the project itself
and every package that ``uv.lock`` installs from a path in this repository
(an editable, directory or virtual source, today the vendored contract
``mdcontract``). Their own licenses are those of the repositories they belong
to (Apache-2.0). The report lists them.

This file uses only the standard library so it runs in any environment.
"""

import argparse
import re
import sys
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from importlib import metadata
from pathlib import Path
from typing import assert_never

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALLOWLIST = REPO_ROOT / "scripts" / "license_allowlist.toml"
DEFAULT_LOCK = REPO_ROOT / "uv.lock"


class Verdict(Enum):
    OK = "ok"
    UNKNOWN = "unknown"
    FORBIDDEN = "forbidden"


# --- SPDX ids ----------------------------------------------------------------

_FORBIDDEN_ID = re.compile(r"^(A?GPL|SSPL)([-+v\s]|$)", re.IGNORECASE)
_OK_ID = re.compile(
    r"^("
    r"MIT(-.*)?|MIT-0|BSD-[1-4]-Clause(-[A-Za-z]+)?|0BSD|Apache(-.*)?|ISC|PSF-2\.0"
    r"|Python-2\.0(\.1)?|CNRI-Python"
    r"|MPL(-.*)?|LGPL(-.*)?|Unlicense|Zlib|CC0-1\.0|HPND(-.*)?|X11|BSL-1\.0|EPL(-.*)?"
    r"|CDDL(-.*)?|Artistic(-.*)?|OFL(-.*)?|UPL-1\.0|WTFPL|NCSA|PostgreSQL|Unicode(-.*)?"
    r"|Python-2\.0\.1"
    r")$",
    re.IGNORECASE,
)


def judge_spdx_id(spdx_id: str) -> Verdict:
    if _FORBIDDEN_ID.match(spdx_id):
        return Verdict.FORBIDDEN
    if _OK_ID.match(spdx_id):
        return Verdict.OK
    return Verdict.UNKNOWN


class SpdxError(ValueError):
    pass


_TOKEN = re.compile(r"\s*(\(|\)|[A-Za-z0-9.+:-]+)")


def _tokenize(expr: str) -> list[str]:
    tokens: list[str] = []
    pos = 0
    expr = expr.strip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m:
            raise SpdxError(f"cannot read {expr!r} at {pos}")
        tokens.append(m.group(1))
        pos = m.end()
        while pos < len(expr) and expr[pos].isspace():
            pos += 1
    return tokens


def _and(values: list[Verdict]) -> Verdict:
    if Verdict.FORBIDDEN in values:
        return Verdict.FORBIDDEN
    if Verdict.UNKNOWN in values:
        return Verdict.UNKNOWN
    return Verdict.OK


def _or(values: list[Verdict]) -> Verdict:
    if Verdict.OK in values:
        return Verdict.OK
    if Verdict.UNKNOWN in values:
        return Verdict.UNKNOWN
    return Verdict.FORBIDDEN


def judge_spdx_expression(expr: str) -> Verdict:
    """Judge an SPDX license expression. Raises SpdxError when it does not parse."""
    tokens = _tokenize(expr)
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def take() -> str:
        nonlocal pos
        if pos >= len(tokens):
            raise SpdxError(f"unexpected end of {expr!r}")
        tok = tokens[pos]
        pos += 1
        return tok

    def primary() -> Verdict:
        tok = take()
        if tok == "(":
            value = or_expr()
            if take() != ")":
                raise SpdxError(f"missing ) in {expr!r}")
            return value
        if tok.upper() in {"AND", "OR", "WITH", ")"}:
            raise SpdxError(f"unexpected {tok!r} in {expr!r}")
        value = judge_spdx_id(tok)
        nxt = peek()
        if nxt is not None and nxt.upper() == "WITH":
            take()
            take()  # the exception id
            if value is Verdict.FORBIDDEN:
                value = Verdict.UNKNOWN
        return value

    def and_expr() -> Verdict:
        values = [primary()]
        while (nxt := peek()) is not None and nxt.upper() == "AND":
            take()
            values.append(primary())
        return _and(values)

    def or_expr() -> Verdict:
        values = [and_expr()]
        while (nxt := peek()) is not None and nxt.upper() == "OR":
            take()
            values.append(and_expr())
        return _or(values)

    result = or_expr()
    if pos != len(tokens):
        raise SpdxError(f"trailing tokens in {expr!r}")
    return result


# --- classifiers and free text ----------------------------------------------

_LESSER = re.compile(
    r"\b(?:GNU\s+)?(?:Lesser|Library)\s+General\s+Public\s+License\b|\bLGPL\w*", re.IGNORECASE
)
_AFFERO = re.compile(r"\bAffero\b|\bAGPL", re.IGNORECASE)
_SSPL = re.compile(r"\bServer\s+Side\s+Public\s+License\b|\bSSPL\b", re.IGNORECASE)
_GPL = re.compile(r"\bGNU\s+General\s+Public\s+License\b|\bGPL", re.IGNORECASE)
_RESTRICTIVE = re.compile(
    r"Commons\s+Clause|Proprietary|non-?commercial|Business\s+Source|\bBUSL\b"
    r"|Elastic\s+License",
    re.IGNORECASE,
)
_PERMISSIVE_TEXT = re.compile(
    r"\bMIT\b|\bBSD\b|\bApache\b|\bISC\b|Permission is hereby granted"
    r"|Redistribution and use in source and binary forms|Mozilla Public License"
    r"|Python Software Foundation|\bPSF\b|Public Domain|\bUnlicense\b|\bzlib\b",
    re.IGNORECASE,
)


def text_signals(text: str) -> set[Verdict]:
    """Every signal in a free-text license field."""
    signals: set[Verdict] = set()
    if _LESSER.search(text):
        signals.add(Verdict.OK)
    outside_lgpl = _LESSER.sub(" ", text)
    if _AFFERO.search(outside_lgpl) or _SSPL.search(outside_lgpl) or _GPL.search(outside_lgpl):
        signals.add(Verdict.FORBIDDEN)
    if _RESTRICTIVE.search(text):
        signals.add(Verdict.UNKNOWN)
    one_line = "\n" not in text.strip()
    if one_line and _PERMISSIVE_TEXT.search(outside_lgpl):
        signals.add(Verdict.OK)
    return signals


def combine(signals: set[Verdict]) -> Verdict:
    if Verdict.FORBIDDEN in signals and Verdict.OK not in signals:
        return Verdict.FORBIDDEN
    if signals == {Verdict.OK}:
        return Verdict.OK
    return Verdict.UNKNOWN


def judge_text(text: str) -> Verdict | None:
    """Verdict from license wording, or None when the text says nothing usable."""
    signals = text_signals(text)
    return combine(signals) if signals else None


def judge_classifier(classifier: str) -> Verdict | None:
    parts = [p.strip() for p in classifier.split("::")]
    if not parts or parts[0] != "License":
        return None
    tail = parts[1:]
    if not tail or tail == ["OSI Approved"]:
        return None
    detail = " :: ".join(tail)
    if tail[0] in {"Other/Proprietary License", "Freely Distributable", "Freeware"}:
        return Verdict.UNKNOWN
    if _AFFERO.search(detail) or _SSPL.search(detail):
        return Verdict.FORBIDDEN
    if _LESSER.search(detail):
        return Verdict.OK
    if _GPL.search(detail):
        return Verdict.FORBIDDEN
    if tail[0] in {"OSI Approved", "Public Domain"} or tail[0].startswith("CC0"):
        return Verdict.OK
    return Verdict.UNKNOWN


def judge_license_field(text: str) -> Verdict | None:
    stripped = text.strip()
    if not stripped or stripped.upper() in {"UNKNOWN", "NONE"}:
        return None
    if "\n" not in stripped and len(stripped) <= 120:
        try:
            verdict = judge_spdx_expression(stripped)
        except SpdxError:
            verdict = Verdict.UNKNOWN
        if verdict is not Verdict.UNKNOWN:
            return verdict
    return judge_text(stripped)


@dataclass(frozen=True)
class DistLicense:
    name: str
    version: str
    expression: str | None
    license_field: str | None
    classifiers: tuple[str, ...]


@dataclass(frozen=True)
class Judgement:
    dist: DistLicense
    verdict: Verdict
    basis: str


def judge(dist: DistLicense) -> Judgement:
    if dist.expression:
        try:
            verdict = judge_spdx_expression(dist.expression)
        except SpdxError:
            return Judgement(dist, Verdict.UNKNOWN, f"unparsable expression {dist.expression!r}")
        return Judgement(dist, verdict, f"License-Expression {dist.expression!r}")

    signals: list[tuple[Verdict, str]] = []
    for c in dist.classifiers:
        v = judge_classifier(c)
        if v is not None:
            signals.append((v, c))
    if dist.license_field:
        v = judge_license_field(dist.license_field)
        if v is not None:
            first_line = dist.license_field.strip().splitlines()[0][:60]
            signals.append((v, f"License {first_line!r}"))

    kinds = {v for v, _ in signals}
    basis = "; ".join(f"{b} [{v.value}]" for v, b in signals) or "no license metadata"
    return Judgement(dist, combine(kinds), basis)


# --- loading -------------------------------------------------------------------


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_distributions(paths: Sequence[str] | None = None) -> list[DistLicense]:
    dists = metadata.distributions(path=list(paths)) if paths else metadata.distributions()
    seen: set[str] = set()
    out: list[DistLicense] = []
    for d in dists:
        meta = d.metadata
        name = meta.get("Name") or ""
        key = normalize(name)
        if not name or key in seen:
            continue
        seen.add(key)
        out.append(
            DistLicense(
                name=name,
                version=meta.get("Version") or "",
                expression=meta.get("License-Expression"),
                license_field=meta.get("License"),
                classifiers=tuple(meta.get_all("Classifier") or ()),
            )
        )
    return sorted(out, key=lambda d: normalize(d.name))


@dataclass(frozen=True)
class AllowEntry:
    name: str
    version: str
    reason: str


@dataclass(frozen=True)
class NotInstalledEntry:
    name: str
    version: str
    license: str
    reason: str


@dataclass(frozen=True)
class Lists:
    allow: list[AllowEntry]
    not_installed: list[NotInstalledEntry]


def _entries(
    path: Path, data: dict[str, object], key: str, fields: tuple[str, ...]
) -> list[list[str]]:
    raw = data.get(key, [])
    if not isinstance(raw, list):
        raise ValueError(f"{path}: {key!r} must be a list of tables")
    rows: list[list[str]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"{path}: {key}[{i}] must be a table")
        values: list[str] = []
        for k in fields:
            v = item.get(k)
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"{path}: {key}[{i}].{k} must be a non-empty string")
            values.append(v)
        rows.append(values)
    return rows


def load_lists(path: Path) -> Lists:
    if not path.is_file():
        return Lists([], [])
    with path.open("rb") as f:
        data = tomllib.load(f)
    allow = [AllowEntry(*r) for r in _entries(path, data, "allow", ("name", "version", "reason"))]
    fields = ("name", "version", "license", "reason")
    not_installed = [NotInstalledEntry(*r) for r in _entries(path, data, "not_installed", fields)]
    return Lists(allow, not_installed)


def load_allowlist(path: Path) -> list[AllowEntry]:
    return load_lists(path).allow


Key = tuple[str, str]  # (normalized name, version): one entry per locked package version


def locked_packages(lock_path: Path) -> dict[Key, str]:
    """(normalized name, version) -> name for every registry package in uv.lock.
    A name locked at two versions (platform markers) gives two keys. The
    project itself (an editable, directory or virtual source) is left out."""
    with lock_path.open("rb") as f:
        data = tomllib.load(f)
    out: dict[Key, str] = {}
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict):
            continue
        name, version, source = pkg.get("name"), pkg.get("version"), pkg.get("source", {})
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        if isinstance(source, dict) and source.keys() & {"editable", "directory", "virtual"}:
            continue
        out[(normalize(name), version)] = name
    return out


def first_party_packages(lock_path: Path) -> list[str]:
    """Names of packages uv.lock installs from a local path (editable,
    directory or virtual source): this repository's own code."""
    with lock_path.open("rb") as f:
        data = tomllib.load(f)
    names: list[str] = []
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict) or not isinstance(pkg.get("name"), str):
            continue
        source = pkg.get("source", {})
        if isinstance(source, dict) and source.keys() & {"editable", "directory", "virtual"}:
            names.append(pkg["name"])
    return sorted(names)


def project_name(root: Path = REPO_ROOT) -> str | None:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return None
    with pyproject.open("rb") as f:
        name = tomllib.load(f).get("project", {}).get("name")
    return name if isinstance(name, str) else None


@dataclass(frozen=True)
class Report:
    judgements: list[Judgement]
    forbidden: list[Judgement]
    unknown_blocking: list[Judgement]
    unknown_allowed: list[tuple[Judgement, AllowEntry]]
    stale_allow: list[AllowEntry]
    uncovered: list[tuple[str, str]] = field(default_factory=list)
    not_installed_ok: list[NotInstalledEntry] = field(default_factory=list)
    not_installed_bad: list[tuple[NotInstalledEntry, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.forbidden
            or self.unknown_blocking
            or self.stale_allow
            or self.uncovered
            or self.not_installed_bad
        )


def _judge_not_installed(
    entries: Iterable[NotInstalledEntry],
    locked: dict[Key, str],
    installed: set[Key],
) -> tuple[list[NotInstalledEntry], list[tuple[NotInstalledEntry, str]], set[Key]]:
    good: list[NotInstalledEntry] = []
    bad: list[tuple[NotInstalledEntry, str]] = []
    covered: set[Key] = set()
    for e in entries:
        key = (normalize(e.name), e.version)
        if key not in locked:
            bad.append((e, f"not in uv.lock at version {e.version}"))
            continue
        if key in installed:
            # Installed on this platform: judged from its own metadata instead.
            continue
        try:
            verdict = judge_spdx_expression(e.license)
        except SpdxError:
            verdict = Verdict.UNKNOWN
        if verdict is not Verdict.OK:
            bad.append((e, f"license {e.license!r} is {verdict.value}"))
            continue
        good.append(e)
        covered.add(key)
    return good, bad, covered


def evaluate(
    dists: Iterable[DistLicense],
    allowlist: Iterable[AllowEntry],
    skip: Iterable[str] = (),
    *,
    locked: dict[Key, str] | None = None,
    not_installed: Iterable[NotInstalledEntry] = (),
) -> Report:
    skipped = {normalize(s) for s in skip}
    allow = {(normalize(a.name), a.version): a for a in allowlist}
    used: set[tuple[str, str]] = set()
    judgements: list[Judgement] = []
    forbidden: list[Judgement] = []
    blocking: list[Judgement] = []
    allowed: list[tuple[Judgement, AllowEntry]] = []
    installed: set[Key] = set()
    for d in dists:
        installed.add((normalize(d.name), d.version))
        if normalize(d.name) in skipped:
            continue
        j = judge(d)
        judgements.append(j)
        match j.verdict:
            case Verdict.OK:
                pass
            case Verdict.FORBIDDEN:
                forbidden.append(j)
            case Verdict.UNKNOWN:
                key = (normalize(d.name), d.version)
                if key in allow:
                    used.add(key)
                    allowed.append((j, allow[key]))
                else:
                    blocking.append(j)
            case _:
                assert_never(j.verdict)
    if locked is None:
        stale = [a for k, a in allow.items() if k not in used]
    else:
        # Stale means "not in uv.lock at this version", the same on every
        # platform; an entry for a package not installed here is not stale.
        stale = [a for k, a in allow.items() if k not in locked]

    uncovered: list[tuple[str, str]] = []
    good: list[NotInstalledEntry] = []
    bad: list[tuple[NotInstalledEntry, str]] = []
    if locked is not None:
        good, bad, covered = _judge_not_installed(not_installed, locked, installed)
        for key, name in sorted(locked.items()):
            if key not in installed and key not in covered and key[0] not in skipped:
                uncovered.append((name, key[1]))
    return Report(judgements, forbidden, blocking, allowed, stale, uncovered, good, bad)


def render(report: Report) -> str:
    lines = [f"{'distribution':32} {'version':16} {'verdict':9} basis"]
    for j in report.judgements:
        lines.append(f"{j.dist.name:32} {j.dist.version:16} {j.verdict.value:9} {j.basis}")
    for e in report.not_installed_ok:
        lines.append(f"{e.name:32} {e.version:16} {'ok':9} not installed here: {e.license!r}")
    sections: list[tuple[str, list[str]]] = [
        (
            "FORBIDDEN (AGPL, GPL or SSPL):",
            [f"{j.dist.name} {j.dist.version}: {j.basis}" for j in report.forbidden],
        ),
        (
            "UNKNOWN, not in the allowlist (add name, exact version and reason):",
            [f"{j.dist.name} {j.dist.version}: {j.basis}" for j in report.unknown_blocking],
        ),
        (
            "Unknown but allowlisted:",
            [f"{j.dist.name} {j.dist.version}: {a.reason}" for j, a in report.unknown_allowed],
        ),
        (
            "Allowlist entries that matched nothing (remove or update):",
            [f"{a.name} {a.version}" for a in report.stale_allow],
        ),
        (
            "LOCKED BUT NOT JUDGED (not installed here; add a [[not_installed]] entry):",
            [f"{name} {version}" for name, version in report.uncovered],
        ),
        (
            "Bad [[not_installed]] entries:",
            [f"{e.name} {e.version}: {why}" for e, why in report.not_installed_bad],
        ),
    ]
    for title, rows in sections:
        if rows:
            lines.append("")
            lines.append(title)
            lines.extend(f"  {r}" for r in rows)
    lines.append("")
    lines.append("license check: " + ("ok" if report.ok else "FAILED"))
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--path",
        action="append",
        help="scan distributions in this folder instead of the running environment (repeatable)",
    )
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument(
        "--lock", type=Path, default=DEFAULT_LOCK, help="uv.lock whose packages must all be judged"
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=None,
        help="distribution to skip (repeatable; default: first-party packages of the lock)",
    )
    args = parser.parse_args(argv)
    lists = load_lists(args.allowlist)
    lock_path: Path = args.lock
    if not lock_path.is_file():
        print(f"license check: lock file not found: {lock_path}")
        return 1
    skip: list[str] = (
        args.skip
        if args.skip is not None
        else sorted({*first_party_packages(lock_path), *[n for n in [project_name()] if n]})
    )
    print("first-party, not judged: " + (", ".join(skip) or "none"))
    report = evaluate(
        load_distributions(args.path),
        lists.allow,
        skip,
        locked=locked_packages(lock_path),
        not_installed=lists.not_installed,
    )
    print(render(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
