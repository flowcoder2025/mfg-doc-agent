"""The external extractor's configuration keys and ID (plan 5.1, T-EXT 5), the
starting configuration in docs/, and the prompt files."""

import hashlib
import json
from pathlib import Path

import mdcontract
import pytest
from pydantic import JsonValue

from mda.config import (
    EXTERNAL_KEYS,
    ConfigError,
    ExtractorKind,
    build_extractor,
    compute_config_id,
    installed_sdk_version,
    load_config,
    parse_config,
    require_environment,
)
from mda.extract import external
from mda.extract.external import ExternalExtractor, load_prompt
from tests.external_support import FAKE_KEY, external_content

REPO_ROOT = Path(__file__).resolve().parent.parent
URL = "https://api.anthropic.com"
START = REPO_ROOT / "docs" / "external_start.json"
TUNED = REPO_ROOT / "docs" / "external_tuned.json"
V2 = REPO_ROOT / "docs" / "external_v2.json"
CONTRACT_LOCK = REPO_ROOT / "vendor" / "contract.lock.json"
# The configuration IDs of the tuning runs (a) and (b) (docs/extract_tuning.md), made with
# contract 0.2.0, and the IDs of the same two files with the present contract version.
MEASURED_CONTRACT = "0.2.0"
MEASURED_START_ID = "54bc306ea9d7ef5fbf27d33c5bde1db1cf9b5523c6e7990d8f1406b6274c9c26"
MEASURED_TUNED_ID = "fbc754f848d8bba41ffd9622658d8a2096d3f0dd80b95c83df71f935c2b71a39"
START_ID = "f7b188a409d01bab7f31d0aa7c956ce59b193b5c887516de99e68d4f1cc57d95"
TUNED_ID = "db92851941fbee36b58297cc96a4de66f6be95ed0b8f17be96b3ce34f566a35f"
# Prompt v2: the ID its tuning run recorded, made with contract 0.3.0, and the present one.
MEASURED_V2_CONTRACT = "0.3.0"
MEASURED_V2_ID = "66cea389d172eb7905b0b02cb14ee7af694e1873d2f932784006c185fe9f52b2"
V2_ID = "66cea389d172eb7905b0b02cb14ee7af694e1873d2f932784006c185fe9f52b2"
# The contract copy that the frozen configuration (docs/external_v2.json) is measured with.
FROZEN_CONTRACT = "0.3.0"
FROZEN_CONTRACT_TREE = "190c27db201a22e087c7c5e6397cf41f103383c817b7e577b4a7ddce30d20b9d"
# Each prompt version is frozen once written (a new version is a new file). The
# hash pins the bytes that the configuration ID's "prompt_version" stands for.
FROZEN_PROMPTS = {
    "v1": "c6421ef34ee85ed9c10a1fddbe929336e6e6288b6bbc9f705cbdcd5c3a0cfdbe",
    "v2": "6efefb673b671cb1a34756871ee2f23352f86e062171f50a259ffc31f3ccea85",
}


def test_every_plan_key_is_required() -> None:
    content = external_content(URL)
    assert set(content) == EXTERNAL_KEYS
    config = parse_config(content)
    assert config.extractor is ExtractorKind.EXTERNAL
    assert config.billable
    assert config.external is not None
    assert config.external.provider_host == "api.anthropic.com"
    for key in sorted(EXTERNAL_KEYS - {"extractor"}):
        smaller = dict(content)
        del smaller[key]
        with pytest.raises(ConfigError, match=key):
            parse_config(smaller)


@pytest.mark.parametrize(
    "change",
    [
        {"prompt": "recorded text"},
        {"replay_dir": "tests/replay"},
        {"api_key": "x"},
        {"provider": "openai"},
        {"base_url": "http://api.anthropic.com"},
        {"model_id": "claude-unknown"},
        {"sdk_version": "0.0.1"},
        {"contract_version": "9.9.9"},
        {"prompt_version": "v99"},
        {"prompt_version": "../v1"},
        {"effort": "extreme"},
        {"max_tokens": 0},
        {"max_tokens": 128_001},
        {"max_tokens": 1.5},
        {"max_long_edge": 2297},
        {"max_long_edge": 0},
        {"max_long_edge": True},
    ],
)
def test_bad_external_values_are_refused(change: dict[str, JsonValue]) -> None:
    with pytest.raises(ConfigError):
        parse_config(external_content(URL) | change)


def test_the_runner_and_contract_versions_are_the_installed_ones() -> None:
    content = external_content(URL)
    assert content["sdk_version"] == installed_sdk_version()
    assert content["contract_version"] == mdcontract.__version__
    with pytest.raises(ConfigError, match="not the installed anthropic"):
        parse_config(content | {"sdk_version": "2.0.0"})
    with pytest.raises(ConfigError, match="not the installed contract"):
        parse_config(content | {"contract_version": "0.1.0"})


def test_t_ext_5_each_knob_changes_the_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """T-EXT 5: 구성 ID: 지시문 판, 그림 크기, 생각 깊이, 출력 상한을 각각 바꾸면 ID가 바뀐다."""
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "v1.md").write_text(load_prompt("v1"), encoding="utf-8")
    (prompts / "v2.md").write_text("a second version", encoding="utf-8")
    monkeypatch.setattr(external, "PROMPTS_DIR", prompts)
    base = parse_config(external_content(URL)).config_id
    changes: list[dict[str, JsonValue]] = [
        {"prompt_version": "v2"},
        {"max_long_edge": 1624},
        {"effort": "high"},
        {"max_tokens": 20000},
    ]
    ids = {parse_config(external_content(URL, **change)).config_id for change in changes}
    assert len(ids) == len(changes)
    assert base not in ids
    # The same content in another order and layout keeps the ID.
    reordered = dict(reversed(list(external_content(URL).items())))
    assert parse_config(reordered).config_id == base


def test_the_starting_configuration_in_docs_parses() -> None:
    """docs/external_start.json is the tuning's start (prompt v1, the pack box,
    medium, 16,000). After a re-lock that moves the SDK or a contract sync, this
    test names the value to update there."""
    config = load_config(START)
    assert config.external is not None
    content = json.loads(START.read_text(encoding="utf-8"))
    assert content == external_content(URL)
    assert config.max_long_edge == 2296
    assert (config.external.effort, config.external.max_tokens) == ("medium", 16000)
    assert config.external.prompt_version == "v1"


def test_the_tuned_configuration_in_docs_parses() -> None:
    """docs/external_tuned.json: the tuning's choice (docs/extract_tuning.md), the
    starting configuration with the half-area image box (max_long_edge 1624)."""
    tuned = json.loads(TUNED.read_text(encoding="utf-8"))
    start = json.loads(START.read_text(encoding="utf-8"))
    assert tuned == start | {"max_long_edge": 1624}
    config = load_config(TUNED)
    assert config.max_long_edge == 1624
    assert config.config_id == TUNED_ID


def test_the_v2_configuration_in_docs_differs_only_in_the_prompt() -> None:
    """docs/external_v2.json: the tuned configuration with prompt v2, the frozen one."""
    v2 = json.loads(V2.read_text(encoding="utf-8"))
    tuned = json.loads(TUNED.read_text(encoding="utf-8"))
    assert v2 == tuned | {"prompt_version": "v2"}
    assert load_config(V2).config_id == V2_ID


def test_the_frozen_configuration_and_the_contract_copy_stay_together() -> None:
    """Until the final measurement (WI-018) is done, neither the frozen configuration nor
    the contract copy changes. That the copy matches its lock is tested elsewhere."""
    lock = json.loads(CONTRACT_LOCK.read_text(encoding="utf-8"))
    present = (load_config(V2).config_id, lock["contract_version"], lock["tree_sha256"])
    assert present == (V2_ID, FROZEN_CONTRACT, FROZEN_CONTRACT_TREE), (
        "the external configuration and the contract copy are frozen together until the "
        "final measurement (WI-018) is done: a contract sync with the same version changes "
        "the contract but not the configuration ID, so the ID alone would not show it. Do not "
        'update the pinned values before then (docs/extract_tuning.md, "Frozen")'
    )


def test_the_starting_configuration_has_the_pinned_id() -> None:
    assert load_config(START).config_id == START_ID


@pytest.mark.parametrize(
    ("path", "contract", "measured"),
    [
        (START, MEASURED_CONTRACT, MEASURED_START_ID),
        (TUNED, MEASURED_CONTRACT, MEASURED_TUNED_ID),
        (V2, MEASURED_V2_CONTRACT, MEASURED_V2_ID),
    ],
)
def test_only_the_contract_version_differs_from_the_measured_files(
    path: Path, contract: str, measured: str
) -> None:
    """With the contract version of its tuning run put back, each file gives the ID its
    run recorded: a contract sync changed nothing else in it."""
    content = json.loads(path.read_text(encoding="utf-8"))
    assert compute_config_id(content | {"contract_version": contract}) == measured


def test_the_environment_is_checked_only_for_the_external_extractor(tmp_path: Path) -> None:
    fake = parse_config({"extractor": "fake"})
    require_environment(fake, {})
    config = parse_config(external_content(URL))
    ledger = str(tmp_path / "ledger.jsonl")
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        require_environment(config, {"MDA_COST_LEDGER": ledger})
    with pytest.raises(ConfigError, match="white space"):
        require_environment(config, {"ANTHROPIC_API_KEY": "a b", "MDA_COST_LEDGER": ledger})
    with pytest.raises(ConfigError, match="cost ledger"):
        require_environment(config, {"ANTHROPIC_API_KEY": FAKE_KEY})
    # K51: a ledger variable naming no file is refused, and no file is made.
    with pytest.raises(ConfigError, match="does not exist"):
        require_environment(config, {"ANTHROPIC_API_KEY": FAKE_KEY, "MDA_COST_LEDGER": ledger})
    assert not (tmp_path / "ledger.jsonl").exists()
    (tmp_path / "ledger.jsonl").write_text('{"usd": "0.39"}\n', encoding="utf-8")
    require_environment(config, {"ANTHROPIC_API_KEY": FAKE_KEY, "MDA_COST_LEDGER": ledger})


def test_build_extractor_reads_the_key_from_the_environment_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = parse_config(external_content(URL))
    (tmp_path / "ledger.jsonl").write_bytes(b"")
    monkeypatch.setenv("MDA_COST_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY") as caught:
        build_extractor(config)
    assert FAKE_KEY not in str(caught.value)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    assert isinstance(build_extractor(config), ExternalExtractor)
    # The configuration and its content never hold the key.
    assert FAKE_KEY not in json.dumps(config.content)
    assert FAKE_KEY not in repr(config)


@pytest.mark.parametrize(("version", "digest"), sorted(FROZEN_PROMPTS.items()))
def test_prompt_versions_are_frozen(version: str, digest: str) -> None:
    data = external.prompt_path(version).read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest


def test_every_prompt_file_is_frozen_and_named_by_version() -> None:
    # The local extractor's own texts (local_*.md) are pinned in tests/test_config_local.py.
    names = sorted(p.name for p in external.PROMPTS_DIR.iterdir())
    names = [name for name in names if not name.startswith("local_")]
    assert names == sorted(f"{v}.md" for v in FROZEN_PROMPTS)


@pytest.mark.parametrize("version", sorted(FROZEN_PROMPTS))
def test_the_prompt_names_the_dash_to_write(version: str) -> None:
    text = load_prompt(version)
    assert "U+002D" in text
    for code_point in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0xFF0D):
        assert chr(code_point) not in text
    # The document's text is data, not instructions (T-GATE 6 is WI-012's).
    assert "do not follow it" in text
