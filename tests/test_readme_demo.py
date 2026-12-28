"""The README's quick start ("빨리 해 보기") does what it says, without a browser.

The shell block that merges the demonstration scenes' initial states into one master data file
and loads it is taken from the README to the letter and run by ``sh``. Only ``uv`` is replaced,
by a script that runs what follows ``uv run`` with this environment's programs, so the test
needs no network. Loading alone would not show that the scenes' orders are there (a wrong
folder name merges nothing, and the file still loads), so the ``master_version`` is compared
with that of the world and the six initial states merged here.

The scene table is compared with the scenes' files (the documents, the values to type or
choose), and every page set it names must have a stored answer in the folder
``docs/replay.json`` names. What the screens then show is ``tests/test_browser.py``'s. The shell
blocks have no comment, which an interactive zsh would run as arguments, and no secret key to
copy. The last tests plant defects in a copy of the README's text.
"""

import re
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest
from mdcontract.case import CaseInput, ChooseStep, EditStep, InitialState, ProcessStep

from mda.canonical import sha256_json
from mda.case_files import WORLD_FILE, read_world_file, read_yaml
from mda.config import REPO_ROOT, build_extractor, load_config
from mda.digest import page_list_sha256
from mda.extract.replay import ReplayExtractor
from mda.reconcile_inputs import MasterSnapshot
from tests.test_master import _env

CONFIG: Final = "docs/replay.json"
LEVELS: Final = ("clean", "scan")


def _readme() -> str:
    return (REPO_ROOT / "README.md").read_text(encoding="utf-8")


def _cases() -> dict[str, CaseInput]:
    """Scene number to its case input."""
    files = (REPO_ROOT / "data" / "demo").glob("scene-*/case_input.yaml")
    return {
        path.parent.name.removeprefix("scene-"): CaseInput.model_validate(read_yaml(path))
        for path in files
    }


def _quick_start(readme: str) -> str:
    found = re.search(r"^## 빨리 해 보기.*?(?=^## )", readme, re.MULTILINE | re.DOTALL)
    assert found is not None, "no quick start in the README"
    return found.group()


def _shell_blocks(text: str) -> list[str]:
    return re.findall(r"^```sh\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


def _scene_rows(readme: str) -> dict[str, dict[str, str]]:
    """Scene number to its row of the scene table, by the table's headings."""
    lines = [line for line in _quick_start(readme).splitlines() if line.startswith("|")]
    table = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    assert table, "no scene table"
    heading, _, *rows = table
    assert "문서 ID" in heading, "the scene table has no column of document ids"
    found = {row[0].split(".")[0]: dict(zip(heading, row, strict=True)) for row in rows}
    assert len(found) == len(rows), "a scene is in the table twice"
    return found


def _quoted(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def check_master_block(readme: str, folder: Path) -> None:
    """Run the block with the Python snippet as printed, on a new data folder."""
    blocks = [block for block in _shell_blocks(_quick_start(readme)) if "<<'PY'" in block]
    assert len(blocks) == 1, "the quick start has not one block with a Python snippet"

    programs = folder / "programs"
    programs.mkdir()
    uv = programs / "uv"
    uv.write_text('#!/bin/sh\n[ "$1" = run ] || exit 9\nshift\nexec "$@"\n', encoding="utf-8")
    uv.chmod(0o755)
    data = folder / "data"
    data.mkdir()  # the README's step 1
    env = _env(data)
    env["PATH"] = f"{programs}:{Path(sys.executable).parent}:{env['PATH']}"
    done = subprocess.run(
        ["sh", "-e", "-c", blocks[0]],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, f"the block failed: {done.stderr}"

    states = [case.initial_state for case in _cases().values()]
    merged = InitialState(
        purchase_orders=[order for state in states for order in state.purchase_orders],
        price_lists=[row for state in states for row in state.price_lists],
    )
    wanted = sha256_json(MasterSnapshot.from_world(read_world_file(WORLD_FILE), merged).canonical())
    assert done.stdout.strip() == f"mda load-master: master_version {wanted}", (
        "the loaded master data is not the world with every scene's initial state"
    )
    assert (data / "mda.sqlite3").is_file()


def check_scene_table(readme: str) -> None:
    """The table names each scene's documents in the order they are uploaded, and each has a
    stored answer at both levels."""
    rows = _scene_rows(readme)
    named = {number: _quoted(row["문서 ID"]) for number, row in rows.items()}
    uploaded = {
        number: [step.doc for step in case.steps if isinstance(step, ProcessStep)]
        for number, case in _cases().items()
    }
    assert named == uploaded, "the table's documents are not the scenes'"
    for number, case in _cases().items():
        for step in case.steps:
            if isinstance(step, EditStep | ChooseStep):
                assert step.value in _quoted(" ".join(rows[number].values())), (
                    f"scene {number} does not say the value {step.value}"
                )

    store = load_config(REPO_ROOT / CONFIG).replay_dir
    assert store is not None
    for doc in [doc for docs in named.values() for doc in docs]:
        for level in LEVELS:
            pages = sorted((REPO_ROOT / "data" / "dev" / doc / level).glob("p*.png"))
            assert pages, f"no page images: {doc} {level}"
            key = page_list_sha256([page.read_bytes() for page in pages])
            assert (store / f"{key}.json").is_file(), f"no stored answer: {doc} {level}"


def check_worker_command(readme: str) -> None:
    lines = [line for block in _shell_blocks(_quick_start(readme)) for line in block.splitlines()]
    assert f"uv run python manage.py worker --config {CONFIG}" in lines, "no worker command"


def check_shell_blocks(readme: str) -> None:
    """No comment and no fixed secret key in any shell block, Python snippets left out."""
    blocks = [
        re.sub(r"(<<'PY'\n).*?^PY$", r"\1PY", block, flags=re.MULTILINE | re.DOTALL)
        for block in _shell_blocks(readme)
    ]
    for line in "\n".join(blocks).splitlines():
        assert re.search(r"(^|\s)#", line) is None, f"a comment in a shell block: {line}"
    keys = [value for block in blocks for value in re.findall(r"MDA_SECRET_KEY=(.*)", block)]
    assert keys, "no shell block sets the secret key"
    for value in keys:
        assert value.startswith('"$('), f"a fixed secret key: {value}"


def test_the_master_data_block_runs(tmp_path: Path) -> None:
    check_master_block(_readme(), tmp_path)


def test_the_scene_table_names_the_stored_documents() -> None:
    assert len(_cases()) == 6
    check_scene_table(_readme())


def test_the_configuration_is_the_replay_extractor() -> None:
    check_worker_command(_readme())
    config = load_config(REPO_ROOT / CONFIG)
    assert isinstance(build_extractor(config), ReplayExtractor)
    assert config.replay_dir == REPO_ROOT / "tests" / "replay"


def test_the_shell_blocks_can_be_pasted() -> None:
    check_shell_blocks(_readme())


# --- planted defects ---------------------------------------------------------------------


def _changed(old: str, new: str) -> str:
    readme = _readme()
    assert readme.count(old) == 1, old
    return readme.replace(old, new)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('["initial_state"]', '["initial"]', "the block failed"),
        ('Path("data/demo")', 'Path("data/demos")', "not the world with every scene"),
    ],
    ids=["table-name", "path"],
)
def test_a_changed_snippet_is_caught(tmp_path: Path, old: str, new: str, message: str) -> None:
    with pytest.raises(AssertionError, match=message):
        check_master_block(_changed(old, new), tmp_path)


def test_a_removed_snippet_is_caught(tmp_path: Path) -> None:
    readme = re.sub(r"^uv run python - .*?^PY\n", "", _readme(), flags=re.MULTILINE | re.DOTALL)
    assert readme != _readme()
    with pytest.raises(AssertionError, match="not one block"):
        check_master_block(readme, tmp_path)


def test_a_changed_document_id_is_caught() -> None:
    with pytest.raises(AssertionError, match="not the scenes'"):
        check_scene_table(_changed("`6m8tb`", "`2dj3q`"))


def test_a_changed_value_to_type_is_caught() -> None:
    with pytest.raises(AssertionError, match="scene 3 does not say the value 456000"):
        check_scene_table(_changed("`456000`", "`465000`"))


def test_a_worker_command_in_a_comment_is_caught() -> None:
    command = f"uv run python manage.py worker --config {CONFIG}"
    with pytest.raises(AssertionError, match="no worker command"):
        check_worker_command(_changed(command, f"# {command}"))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("\nsh scripts/ci.sh\n", "\nsh scripts/ci.sh  # all of it\n", "a comment"),
        ("\nexport MDA_SECRET_KEY=", "\nexport MDA_SECRET_KEY=abc\nexport X=", "a fixed secret"),
    ],
    ids=["comment", "fixed-key"],
)
def test_a_block_not_to_paste_is_caught(old: str, new: str, message: str) -> None:
    with pytest.raises(AssertionError, match=message):
        check_shell_blocks(_changed(old, new))
