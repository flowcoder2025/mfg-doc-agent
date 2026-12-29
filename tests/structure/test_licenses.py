"""Dependency license check (scripts/check_licenses.py) and bundled license
texts (tools/repo_rules/bundled_licenses.py), on planted metadata."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_licenses as cl
from tools.repo_rules import bundled_licenses
from tools.repo_rules.common import REPO_ROOT

V = cl.Verdict
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "licenses"
GPL2_FULL = (FIXTURES / "gpl-2.0.txt").read_text(encoding="utf-8")
GPL3_FULL = (FIXTURES / "gpl-3.0.txt").read_text(encoding="utf-8")
LGPL3_FULL = (FIXTURES / "lgpl-3.0.txt").read_text(encoding="utf-8")


def dist(
    name: str = "pkg",
    *,
    expression: str | None = None,
    license_field: str | None = None,
    classifiers: tuple[str, ...] = (),
    version: str = "1.0",
) -> cl.DistLicense:
    return cl.DistLicense(name, version, expression, license_field, classifiers)


def plant(
    site: Path,
    name: str,
    version: str = "1.0",
    *,
    expression: str | None = None,
    license_field: str | None = None,
    classifiers: tuple[str, ...] = (),
) -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    if expression is not None:
        lines.append(f"License-Expression: {expression}")
    if license_field is not None:
        folded = license_field.replace("\n", "\n        ")
        lines.append(f"License: {folded}")
    lines.extend(f"Classifier: {c}" for c in classifiers)
    (info / "METADATA").write_text("\n".join(lines) + "\n\n", encoding="utf-8")


def write_lock(path: Path, packages: dict[str, str]) -> Path:
    body = ['version = 1\nrequires-python = ">=3.12"\n']
    body.append('[[package]]\nname = "app"\nversion = "0.1.0"\nsource = { editable = "." }\n')
    for name, version in packages.items():
        body.append(
            f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
        )
    path.write_text("\n".join(body), encoding="utf-8")
    return path


# --- SPDX expressions ----------------------------------------------------------


@pytest.mark.parametrize(
    ("expr", "verdict"),
    [
        ("MIT", V.OK),
        ("BSD-3-Clause", V.OK),
        ("Apache-2.0 OR BSD-2-Clause", V.OK),
        ("LGPL-2.1-or-later", V.OK),
        ("LGPL-3.0-only", V.OK),
        ("MPL-2.0", V.OK),
        ("GPL-3.0-only", V.FORBIDDEN),
        ("GPL-2.0-or-later", V.FORBIDDEN),
        ("GPL-2.0+", V.FORBIDDEN),
        ("AGPL-3.0-or-later", V.FORBIDDEN),
        ("SSPL-1.0", V.FORBIDDEN),
        ("MIT OR GPL-3.0-only", V.OK),
        ("MIT AND GPL-3.0-only", V.FORBIDDEN),
        ("(MIT OR Apache-2.0) AND AGPL-3.0-only", V.FORBIDDEN),
        ("GPL-2.0-only OR AGPL-3.0-only", V.FORBIDDEN),
        ("GPL-2.0-only WITH Classpath-exception-2.0", V.UNKNOWN),
        ("Apache-2.0 WITH LLVM-exception", V.OK),
        ("LicenseRef-Proprietary", V.UNKNOWN),
        ("BSD-Protection", V.UNKNOWN),
        ("GPL-3.0-only OR LicenseRef-Custom", V.UNKNOWN),
    ],
)
def test_spdx_expressions(expr: str, verdict: cl.Verdict) -> None:
    assert cl.judge_spdx_expression(expr) is verdict


@pytest.mark.parametrize("expr", ["MIT OR", "(MIT", "MIT)", "AND MIT", "MIT, BSD"])
def test_unparsable_expression_is_unknown(expr: str) -> None:
    assert cl.judge(dist(expression=expr)).verdict is V.UNKNOWN


# --- LGPL is never forbidden, in all three metadata forms ---------------------------


@pytest.mark.parametrize(
    "d",
    [
        dist(expression="LGPL-2.1-only"),
        dist(
            classifiers=(
                "License :: OSI Approved :: GNU Library or Lesser General Public License (LGPL)",
            )
        ),
        dist(
            classifiers=(
                "License :: OSI Approved :: "
                "GNU Lesser General Public License v3 or later (LGPLv3+)",
            )
        ),
        dist(license_field="LGPL"),
        dist(license_field="LGPLv3+"),
        dist(license_field="GNU Lesser General Public License v3"),
        dist(license_field=LGPL3_FULL),
    ],
)
def test_lgpl_is_never_forbidden(d: cl.DistLicense) -> None:
    assert cl.judge(d).verdict is not V.FORBIDDEN


def test_lgpl_full_text_alone_is_unknown() -> None:
    """The LGPL text cites the GPL, so its signals disagree: the verdict is unknown."""
    assert cl.judge(dist(license_field=LGPL3_FULL)).verdict is V.UNKNOWN


@pytest.mark.parametrize(
    "d",
    [
        dist(classifiers=("License :: OSI Approved :: GNU General Public License v3 (GPLv3)",)),
        dist(classifiers=("License :: OSI Approved :: GNU General Public License (GPL)",)),
        dist(classifiers=("License :: OSI Approved :: GNU Affero General Public License v3",)),
        dist(
            classifiers=(
                "License :: Other/Proprietary License",
                "License :: OSI Approved :: GNU General Public License v2 (GPLv2)",
            )
        ),
        dist(license_field="GPL"),
        dist(license_field="GPLv2"),
        dist(license_field="AGPL-3.0"),
        dist(license_field="GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007"),
        dist(license_field="GNU AFFERO GENERAL PUBLIC LICENSE\nVersion 3"),
        dist(license_field="Server Side Public License"),
        # The GPL 2 text ends by pointing at the LGPL; with a GPL classifier it is forbidden.
        dist(
            license_field=GPL2_FULL,
            classifiers=("License :: OSI Approved :: GNU General Public License v2 (GPLv2)",),
        ),
    ],
)
def test_forbidden_forms(d: cl.DistLicense) -> None:
    assert cl.judge(d).verdict is V.FORBIDDEN


@pytest.mark.parametrize(
    "field",
    [
        # R9: none of these may come out ok
        GPL2_FULL,
        GPL3_FULL,
        "GNU GENERAL PUBLIC LICENSE\nVersion 2, June 1991\n...\nIf this is what you want to do, "
        "use the GNU Lesser General\nPublic License instead of this License.\n",
        "GNU GPL v3, parts LGPL",
        "Apache 2.0 with Commons Clause",
        "Proprietary. All rights reserved.\nPortions derived from MIT-licensed code.",
        "GPL/BSD",
        "Copyright (c) 2026\nPermission is hereby granted, free of charge, to any person",
    ],
)
def test_free_text_is_not_ok(field: str) -> None:
    assert cl.judge(dist(license_field=field)).verdict is not V.OK


@pytest.mark.parametrize(
    ("d", "verdict"),
    [
        (dist(license_field="MIT"), V.OK),
        (dist(license_field="BSD-3-Clause"), V.OK),
        (dist(license_field="MIT License"), V.OK),
        (dist(classifiers=("License :: OSI Approved :: MIT License",)), V.OK),
        (dist(classifiers=("License :: OSI Approved :: BSD License",)), V.OK),
        (
            dist(
                license_field="Copyright (c) 2026\nPermission is hereby granted, free of charge",
                classifiers=("License :: OSI Approved :: MIT License",),
            ),
            V.OK,
        ),
        (dist(), V.UNKNOWN),
        (dist(license_field="UNKNOWN"), V.UNKNOWN),
        (dist(classifiers=("License :: OSI Approved",)), V.UNKNOWN),
        (dist(classifiers=("License :: Other/Proprietary License",)), V.UNKNOWN),
        (dist(license_field="Some custom terms, see the website"), V.UNKNOWN),
        (
            dist(
                classifiers=(
                    "License :: OSI Approved :: MIT License",
                    "License :: OSI Approved :: GNU General Public License v3 (GPLv3)",
                )
            ),
            V.UNKNOWN,
        ),
        (dist(expression="MIT", classifiers=("License :: OSI Approved :: GNU GPL",)), V.OK),
    ],
)
def test_other_forms(d: cl.DistLicense, verdict: cl.Verdict) -> None:
    assert cl.judge(d).verdict is verdict


# --- allowlist, lock coverage and reporting -----------------------------------------


def test_allowlist_clears_unknown_only_at_exact_version() -> None:
    dists = [dist("mystery", version="2.0"), dist("gpl-thing", license_field="GPL")]
    allow = [
        cl.AllowEntry("mystery", "2.0", "license file is MIT"),
        cl.AllowEntry("gpl-thing", "1.0", "trying to clear a forbidden one"),
    ]
    report = cl.evaluate(dists, allow)
    assert [j.dist.name for j in report.forbidden] == ["gpl-thing"]
    assert report.unknown_blocking == []
    assert [j.dist.name for j, _ in report.unknown_allowed] == ["mystery"]
    assert not report.ok

    other_version = cl.evaluate([dist("mystery", version="2.1")], allow[:1])
    assert [j.dist.name for j in other_version.unknown_blocking] == ["mystery"]
    assert [a.name for a in other_version.stale_allow] == ["mystery"]


def test_stale_allowlist_entry_fails() -> None:
    report = cl.evaluate([dist(expression="MIT")], [cl.AllowEntry("gone", "1.0", "old")])
    assert not report.ok


def test_first_party_packages_come_from_local_sources(tmp_path: Path) -> None:
    lock = write_lock(tmp_path / "uv.lock", {"pydantic": "2.0"})
    text = lock.read_text(encoding="utf-8")
    text += '\n[[package]]\nname = "contractpkg"\nversion = "0.1.0"\n'
    text += 'source = { editable = "vendor/contract" }\n'
    text += '\n[[package]]\nname = "localdir"\nversion = "1.0"\nsource = { directory = "x" }\n'
    lock.write_text(text, encoding="utf-8")
    assert cl.first_party_packages(lock) == ["app", "contractpkg", "localdir"]
    assert set(cl.locked_packages(lock)) == {("pydantic", "2.0")}


def test_skip_removes_the_project_itself() -> None:
    report = cl.evaluate([dist("mda")], [], skip=["mda"])
    assert report.judgements == []
    assert report.ok


def test_locked_but_not_installed_needs_an_entry() -> None:
    locked = {("installed", "1.0"): "installed", ("winonly", "0.4.6"): "winonly"}
    dists = [dist("installed", expression="MIT")]
    missing = cl.evaluate(dists, [], locked=locked)
    assert missing.uncovered == [("winonly", "0.4.6")]
    assert not missing.ok

    entry = cl.NotInstalledEntry("winonly", "0.4.6", "BSD-3-Clause", "Windows only")
    covered = cl.evaluate(dists, [], locked=locked, not_installed=[entry])
    assert covered.ok, cl.render(covered)


@pytest.mark.parametrize(
    ("entry", "why"),
    [
        (cl.NotInstalledEntry("winonly", "0.4.6", "GPL-3.0-only", "x"), "forbidden"),
        (cl.NotInstalledEntry("winonly", "0.4.6", "LicenseRef-X", "x"), "unknown"),
        (cl.NotInstalledEntry("winonly", "0.4.5", "MIT", "x"), "not in uv.lock"),
        (cl.NotInstalledEntry("gone", "1.0", "MIT", "x"), "not in uv.lock"),
    ],
)
def test_bad_not_installed_entries(entry: cl.NotInstalledEntry, why: str) -> None:
    locked = {("installed", "1.0"): "installed", ("winonly", "0.4.6"): "winonly"}
    report = cl.evaluate(
        [dist("installed", expression="MIT")], [], locked=locked, not_installed=[entry]
    )
    assert not report.ok
    assert any(why in reason for _, reason in report.not_installed_bad)


def test_each_locked_version_needs_its_own_judgement(tmp_path: Path) -> None:
    """Codex R5: a name locked at two versions; the installed one does not
    cover the other."""
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "sample"\nversion = "1.0"\nsource = {registry = "x"}\n'
        '[[package]]\nname = "sample"\nversion = "2.0"\nsource = {registry = "x"}\n',
        encoding="utf-8",
    )
    locked = cl.locked_packages(lock)
    assert set(locked) == {("sample", "1.0"), ("sample", "2.0")}
    report = cl.evaluate([dist("sample", version="1.0", expression="MIT")], [], locked=locked)
    assert report.uncovered == [("sample", "2.0")]
    assert not report.ok
    entry = cl.NotInstalledEntry("sample", "2.0", "MIT", "other platform")
    covered = cl.evaluate(
        [dist("sample", version="1.0", expression="MIT")], [], locked=locked, not_installed=[entry]
    )
    assert covered.ok, cl.render(covered)


def test_installed_version_must_be_the_locked_one() -> None:
    locked = {("sample", "2.0"): "sample"}
    report = cl.evaluate([dist("sample", version="1.0", expression="MIT")], [], locked=locked)
    assert report.uncovered == [("sample", "2.0")]


def test_entry_for_an_installed_package_is_not_used() -> None:
    """On a platform where the package is installed, its metadata decides."""
    locked = {("winonly", "0.4.6"): "winonly"}
    entry = cl.NotInstalledEntry("winonly", "0.4.6", "MIT", "Windows only")
    installed_ok = cl.evaluate(
        [dist("winonly", version="0.4.6", expression="MIT")],
        [],
        locked=locked,
        not_installed=[entry],
    )
    assert installed_ok.ok
    installed_gpl = cl.evaluate(
        [dist("winonly", version="0.4.6", expression="GPL-3.0-only")],
        [],
        locked=locked,
        not_installed=[entry],
    )
    assert not installed_gpl.ok


def test_allow_entry_is_stale_only_when_not_locked() -> None:
    locked = {("other", "1.0"): "other", ("mystery", "2.0"): "mystery"}
    allow = [cl.AllowEntry("mystery", "2.0", "license file is MIT")]
    elsewhere = [cl.NotInstalledEntry("mystery", "2.0", "MIT", "other platform")]
    # mystery is not installed on this platform: the allow entry is not stale.
    not_here = cl.evaluate(
        [dist("other", expression="MIT")], allow, locked=locked, not_installed=elsewhere
    )
    assert not_here.ok, cl.render(not_here)
    # Installed here with unknown metadata: the allow entry clears it.
    here = cl.evaluate(
        [dist("other", expression="MIT"), dist("mystery", version="2.0")], allow, locked=locked
    )
    assert here.ok, cl.render(here)
    # Not in the lock at that version: stale everywhere.
    unlocked = cl.evaluate(
        [dist("other", expression="MIT")], allow, locked={("other", "1.0"): "other"}
    )
    assert not unlocked.ok


def test_repository_lock_is_fully_covered() -> None:
    """Every package in uv.lock is judged here: installed and judged from its
    metadata, or listed under [[not_installed]] (review 8)."""
    lists = cl.load_lists(cl.DEFAULT_ALLOWLIST)
    first_party = cl.first_party_packages(cl.DEFAULT_LOCK)
    assert first_party == ["mda", "mdcontract"]
    report = cl.evaluate(
        cl.load_distributions(),
        lists.allow,
        first_party,
        locked=cl.locked_packages(cl.DEFAULT_LOCK),
        not_installed=lists.not_installed,
    )
    assert report.uncovered == []
    assert report.not_installed_bad == []
    assert report.ok, cl.render(report)


def test_allowlist_requires_reason(tmp_path: Path) -> None:
    path = tmp_path / "allow.toml"
    path.write_text('[[allow]]\nname = "x"\nversion = "1"\nreason = ""\n', encoding="utf-8")
    with pytest.raises(ValueError, match="reason"):
        cl.load_allowlist(path)


# --- end to end on planted site folders --------------------------------------------


def run_script(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_licenses.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_script_fails_on_planted_gpl(tmp_path: Path) -> None:
    site = tmp_path / "site"
    plant(site, "fine", expression="MIT")
    lgpl = "License :: OSI Approved :: GNU Lesser General Public License v2 (LGPLv2)"
    plant(site, "lesser", classifiers=(lgpl,))
    plant(site, "bad", license_field="GPLv3")
    lock = write_lock(tmp_path / "uv.lock", {"fine": "1.0", "lesser": "1.0", "bad": "1.0"})
    result = run_script(
        "--path", str(site), "--allowlist", str(tmp_path / "none.toml"), "--lock", str(lock)
    )
    assert result.returncode == 1, result.stdout
    forbidden_part = result.stdout.split("FORBIDDEN")[1]
    assert "bad 1.0" in forbidden_part
    assert "lesser" not in forbidden_part


def test_script_fails_on_unknown_until_allowlisted(tmp_path: Path) -> None:
    site = tmp_path / "site"
    plant(site, "fine", expression="MIT")
    plant(site, "mystery", version="0.3")
    lock = write_lock(tmp_path / "uv.lock", {"fine": "1.0", "mystery": "0.3"})
    allow = tmp_path / "allow.toml"
    allow.write_text("allow = []\n", encoding="utf-8")
    args = ["--path", str(site), "--allowlist", str(allow), "--lock", str(lock)]
    first = run_script(*args)
    assert first.returncode == 1
    assert "mystery 0.3" in first.stdout

    allow.write_text(
        '[[allow]]\nname = "mystery"\nversion = "0.3"\nreason = "LICENSE file is BSD-3-Clause"\n',
        encoding="utf-8",
    )
    second = run_script(*args)
    assert second.returncode == 0, second.stdout


def test_script_fails_on_locked_package_never_judged(tmp_path: Path) -> None:
    site = tmp_path / "site"
    plant(site, "fine", expression="MIT")
    lock = write_lock(tmp_path / "uv.lock", {"fine": "1.0", "colorama": "0.4.6"})
    result = run_script(
        "--path", str(site), "--allowlist", str(tmp_path / "none.toml"), "--lock", str(lock)
    )
    assert result.returncode == 1
    assert "LOCKED BUT NOT JUDGED" in result.stdout
    assert "colorama 0.4.6" in result.stdout


def test_script_passes_clean_site(tmp_path: Path) -> None:
    site = tmp_path / "site"
    plant(site, "a", expression="Apache-2.0")
    plant(site, "b", license_field="MIT")
    lock = write_lock(tmp_path / "uv.lock", {"a": "1.0", "b": "1.0"})
    result = run_script(
        "--path", str(site), "--allowlist", str(tmp_path / "none.toml"), "--lock", str(lock)
    )
    assert result.returncode == 0, result.stdout


# --- bundled license texts (PDFium) -------------------------------------------------

LOCK_WITH_PDFIUM = """
version = 1
requires-python = ">=3.12"

[[package]]
name = "PyPDFium2"
version = "5.0.0"

[[package]]
name = "django"
version = "5.2.19"
"""

PDFIUM_TEXT = "Copyright 2014 The PDFium Authors\n" + "Redistribution and use permitted. " * 10


def test_repository_bundled_licenses() -> None:
    assert bundled_licenses.check(REPO_ROOT) == []


def _license_file(root: Path) -> Path:
    path = root / "THIRD_PARTY_LICENSES" / "pdfium" / "LICENSE"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_pdfium_license_required_when_locked(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PDFIUM, encoding="utf-8")
    found = bundled_licenses.check(tmp_path)
    assert [v.path for v in found] == ["THIRD_PARTY_LICENSES/pdfium/LICENSE"]
    _license_file(tmp_path).write_text(PDFIUM_TEXT, encoding="utf-8")
    assert bundled_licenses.check(tmp_path) == []


@pytest.mark.parametrize("content", ["", "   \n", "TODO", "x" * 400])
def test_pdfium_license_must_be_real_text(tmp_path: Path, content: str) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PDFIUM, encoding="utf-8")
    _license_file(tmp_path).write_text(content, encoding="utf-8")
    assert bundled_licenses.check(tmp_path), repr(content)


def test_pdfium_license_link_and_case(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PDFIUM, encoding="utf-8")
    real = tmp_path / "elsewhere.txt"
    real.write_text(PDFIUM_TEXT, encoding="utf-8")
    os.symlink(real, _license_file(tmp_path))
    assert bundled_licenses.check(tmp_path)


def test_pdfium_license_folder_case_must_match(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PDFIUM, encoding="utf-8")
    lower = tmp_path / "third_party_licenses" / "pdfium" / "LICENSE"
    lower.parent.mkdir(parents=True)
    lower.write_text(PDFIUM_TEXT, encoding="utf-8")
    assert bundled_licenses.check(tmp_path)


def test_pdfium_raw_package_counts(tmp_path: Path) -> None:
    lock = LOCK_WITH_PDFIUM.replace('name = "PyPDFium2"', 'name = "pypdfium2_raw"')
    (tmp_path / "uv.lock").write_text(lock, encoding="utf-8")
    assert bundled_licenses.check(tmp_path)


def test_pdfium_license_not_required_without_package(tmp_path: Path) -> None:
    lock = LOCK_WITH_PDFIUM.replace('name = "PyPDFium2"', 'name = "sqlparse"')
    (tmp_path / "uv.lock").write_text(lock, encoding="utf-8")
    assert bundled_licenses.check(tmp_path) == []


# --- bundled license texts (Pillow) --------------------------------------------------

LOCK_WITH_PILLOW = LOCK_WITH_PDFIUM.replace('name = "PyPDFium2"', 'name = "Pillow"')
PILLOW_TEXT = (
    "Pillow is licensed under the MIT-CMU License.\n"
    "The wheels bundle libjpeg-turbo, libpng and zlib; their licenses follow.\n"
    + "Permission is granted. "
    * 10
)


def _pillow_license(root: Path) -> Path:
    path = root / "THIRD_PARTY_LICENSES" / "pillow" / "LICENSE"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_pillow_license_required_when_locked(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PILLOW, encoding="utf-8")
    found = bundled_licenses.check(tmp_path)
    assert [v.path for v in found] == ["THIRD_PARTY_LICENSES/pillow/LICENSE"]
    _pillow_license(tmp_path).write_text(PILLOW_TEXT, encoding="utf-8")
    assert bundled_licenses.check(tmp_path) == []


@pytest.mark.parametrize("missing", ["Pillow", "libjpeg", "libpng", "zlib"])
def test_pillow_license_must_name_the_bundled_libraries(tmp_path: Path, missing: str) -> None:
    (tmp_path / "uv.lock").write_text(LOCK_WITH_PILLOW, encoding="utf-8")
    _pillow_license(tmp_path).write_text(PILLOW_TEXT.replace(missing, "x"), encoding="utf-8")
    assert bundled_licenses.check(tmp_path)


def test_missing_or_broken_lock_is_a_violation(tmp_path: Path) -> None:
    assert bundled_licenses.check(tmp_path)
    (tmp_path / "uv.lock").write_text("[[package]\nname=", encoding="utf-8")
    assert bundled_licenses.check(tmp_path)
