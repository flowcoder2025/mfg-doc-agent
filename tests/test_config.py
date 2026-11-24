"""The configuration file and the configuration ID (docs/JOBS.md)."""

import hashlib
from pathlib import Path

import pytest
from pydantic import JsonValue

from mda.cli import main
from mda.config import (
    DEFAULT_MAX_LONG_EDGE,
    REPO_ROOT,
    ConfigError,
    build_extractor,
    compute_config_id,
    load_config,
    parse_config,
)
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.extract.replay import ReplayExtractor


def test_config_id_is_the_hash_of_canonical_json() -> None:
    content: dict[str, JsonValue] = {"prompt": "v1", "extractor": "replay", "max_long_edge": 2296}
    canonical = '{"extractor":"replay","max_long_edge":2296,"prompt":"v1"}'
    assert compute_config_id(content) == hashlib.sha256(canonical.encode()).hexdigest()


def test_config_id_ignores_key_order_and_layout(tmp_path: Path) -> None:
    one = tmp_path / "one.json"
    two = tmp_path / "two.json"
    one.write_text('{"extractor": "fake", "prompt": "판 1"}', encoding="utf-8")
    two.write_text('{\n  "prompt": "판 1",\n  "extractor": "fake"\n}\n', encoding="utf-8")
    assert load_config(one).config_id == load_config(two).config_id


@pytest.mark.parametrize(
    "change",
    [{"prompt": "v2"}, {"max_long_edge": 1624}, {"fake_default": "timeout"}],
)
def test_any_changed_value_changes_the_id(change: dict[str, JsonValue]) -> None:
    base: dict[str, JsonValue] = {"extractor": "fake", "prompt": "v1"}
    assert parse_config(base).config_id != parse_config(base | change).config_id


def test_defaults_and_extractors() -> None:
    replay = parse_config({"extractor": "replay"})
    assert replay.max_long_edge == DEFAULT_MAX_LONG_EDGE
    assert replay.replay_dir == REPO_ROOT / "tests" / "replay"
    assert isinstance(build_extractor(replay), ReplayExtractor)
    key = "ab" * 32
    fake = parse_config(
        {"extractor": "fake", "fake_default": "refusal", "fake_outcomes": {key: "timeout"}}
    )
    assert fake.fake_default is FakeOutcome.REFUSAL
    assert fake.fake_outcomes == {key: FakeOutcome.TIMEOUT}
    assert isinstance(build_extractor(fake), FakeExtractor)
    assert fake.options(None).max_long_edge == DEFAULT_MAX_LONG_EDGE


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"extractor": "external"},
        {"extractor": "fake", "replay_dir": "x"},
        {"extractor": "replay", "fake_default": "success"},
        {"extractor": "fake", "max_long_edge": 0},
        {"extractor": "fake", "max_long_edge": True},
        {"extractor": "fake", "max_long_edge": "2296"},
        {"extractor": "fake", "prompt": 1},
        {"extractor": "fake", "fake_default": "slow"},
        {"extractor": "fake", "fake_outcomes": ["timeout"]},
        {"extractor": "fake", "fake_outcomes": {"ab" * 32: "slow"}},
        {"extractor": "fake", "fake_outcomes": {"ab": "timeout"}},
    ],
)
def test_bad_content_is_refused(content: dict[str, JsonValue]) -> None:
    with pytest.raises(ConfigError):
        parse_config(content)


def test_extract_batch_needs_its_arguments() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["extract-batch", "somewhere"])
    assert exc.value.code == 2
