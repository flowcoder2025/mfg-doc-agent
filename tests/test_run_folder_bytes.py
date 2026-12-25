"""The run folders of the external, replay and fake configurations, byte for byte.

Each run folder (``extract-batch`` and ``run-case``) and the bodies of the requests the
external extractor sends are compared, as SHA-256, with ``tests/fixtures/run_folders.json``.
Its values were made with this same file on commit 68f6a41, before the local extractor
(WI-017A) was added. The external extractor talks to the fake provider on the loopback
address; the pages are the synthetic ones of ``data/dev`` (not images made here, whose
compressed bytes could differ between platforms).

``app_commit`` is a fixed text, and the external configuration recorded in ``run.json``
names a fixed address in place of the fake provider's port; nothing else is replaced.
"""

import json
from pathlib import Path
from typing import Final

import pytest
from mdcontract.enums import Level, OracleMode
from pydantic import JsonValue

from mda.batch import run_extract_batch
from mda.case_files import WORLD_FILE, read_case, read_world_file
from mda.config import build_extractor, parse_config
from mda.digest import page_list_sha256, sha256_hex
from mda.run_case import run_case
from tests.external_support import FAKE_KEY, external_content, good_text
from tests.fake_anthropic import FakeProvider, Reply, Script, message, success_reply, text_block

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
EXPECTED: Final = REPO_ROOT / "tests" / "fixtures" / "run_folders.json"
SCENE: Final = REPO_ROOT / "data" / "demo" / "scene-1"
PAGES: Final = REPO_ROOT / "data" / "dev"
COMMIT: Final = "f" * 40
FIXED_ADDRESS: Final = "http://127.0.0.1:9"
WHY: Final = (
    "the output of an existing configuration changed. That is expected only when the contract"
    " copy, the anthropic SDK (its version is in the configuration and it writes the request)"
    " or the data of the test changed on purpose; then make the values again on a commit whose"
    " output is known to be right. Any other difference is a change of a frozen output"
)


def scene_documents() -> list[str]:
    case = (SCENE / "case_input.yaml").read_text(encoding="utf-8")
    return sorted(p.name for p in PAGES.iterdir() if p.is_dir() and p.name in case)


def page_bytes(doc: str) -> list[bytes]:
    return [p.read_bytes() for p in sorted((PAGES / doc / "clean").glob("p*.png"))]


def batch_documents() -> list[str]:
    """The scene's documents (the replay store has them) and two it does not have."""
    scene = scene_documents()
    others = sorted(p.name for p in PAGES.iterdir() if p.is_dir() and p.name not in scene)
    return sorted([*scene, *others[:2]])


def copy_pages(docs: list[str], root: Path) -> None:
    for doc in docs:
        (root / doc).mkdir(parents=True)
        for number, data in enumerate(page_bytes(doc), 1):
            (root / doc / f"p{number}.png").write_bytes(data)


def configuration(kind: str, address: str) -> dict[str, JsonValue]:
    docs = batch_documents()
    match kind:
        case "external":
            return external_content(address)
        case "replay":
            return {"extractor": "replay", "prompt": "v2"}
        case _:
            outcomes: dict[str, JsonValue] = {
                page_list_sha256(page_bytes(docs[0])): "semantic",
                page_list_sha256(page_bytes(docs[1])): "timeout",
            }
            return {"extractor": "fake", "fake_outcomes": outcomes}


def replies() -> Script:
    """One refused text, one answer cut off, an error, and good answers for the rest."""
    docs = batch_documents()
    cut = message([text_block("{")], stop_reason="max_tokens", output_tokens=16000)
    counted = {doc: len(page_bytes(doc)) for doc in docs}
    by_pages = {
        page_list_sha256(page_bytes(doc)): success_reply(good_text(counted[doc])) for doc in docs
    }
    by_pages[page_list_sha256(page_bytes(docs[0]))] = success_reply("not JSON")
    by_pages[page_list_sha256(page_bytes(docs[1]))] = Reply("stream", cut)
    return Script(success_reply(good_text(1)), by_pages)


def folder_hashes(folder: Path) -> dict[str, str]:
    return {p.name: sha256_hex(p.read_bytes()) for p in sorted(folder.iterdir())}


def compare(name: str, actual: dict[str, str]) -> None:
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    assert actual == expected[name], f"{name}: {WHY}"


@pytest.mark.parametrize("command", ["extract-batch", "run-case"])
@pytest.mark.parametrize("kind", ["external", "replay", "fake"])
def test_the_run_folder_is_the_one_of_the_base_commit(
    app_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, command: str
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    monkeypatch.setenv("MDA_COST_LEDGER", str(ledger))
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    out = tmp_path / "out"
    script = replies()
    recorded = parse_config(configuration(kind, FIXED_ADDRESS))
    with FakeProvider(script) as provider:
        extractor = build_extractor(parse_config(configuration(kind, provider.base_url)))
        if command == "extract-batch":
            copy_pages(batch_documents(), tmp_path / "batch")
            run_extract_batch(tmp_path / "batch", recorded, out, extractor, COMMIT)
        else:
            case = tmp_path / "case"
            copy_pages(scene_documents(), case / "docs")
            (case / "case_input.yaml").write_bytes((SCENE / "case_input.yaml").read_bytes())
            files = read_case(case, None, OracleMode.NONE)
            world = read_world_file(WORLD_FILE)
            run_case(files, world, recorded, extractor, out, level=Level.CLEAN, commit=COMMIT)
    hashes = folder_hashes(out)
    assert "run.json" in hashes
    if kind == "external":
        assert script.requests != []
        for number, request in enumerate(script.requests, 1):
            hashes[f"request {number}"] = sha256_hex(request.raw)
    else:
        assert script.requests == []
    compare(f"{kind} {command}", hashes)
