"""The extractor configuration file (``--config``) and the configuration ID.

The file is one JSON object (``mdcontract.layout.read_config``). ``config_id`` is
the SHA-256 (lowercase hex) of the object written as canonical JSON: keys
sorted, separators ``,`` and ``:`` without spaces, non-ASCII characters kept,
UTF-8. Two files with the same content in another key order or layout have the
same ID; any changed value gives another ID (docs/JOBS.md).

Keys this work item knows (any other key is an error):

``extractor``      required: ``replay`` or ``fake``
``max_long_edge``  optional positive integer, default ``DEFAULT_MAX_LONG_EDGE``;
                   passed to the extractor as ``ExtractOptions.max_long_edge``
``prompt``         optional text, recorded only (the replay and fake extractors
                   use no prompt)
``replay_dir``     ``replay`` only, optional: the store folder, absolute or
                   relative to the repository root; default ``tests/replay``
``fake_default``   ``fake`` only, optional outcome name, default ``success``
``fake_outcomes``  ``fake`` only, optional object: page-list hash
                   (``mda.extract.replay.replay_key``, 64 lowercase hex digits;
                   anything else is refused) to outcome name

A value that is not plain JSON (NaN, Infinity) is an error (``ConfigError``).

WI-008 adds the external extractor and makes the keys of plan 5.1 ("구성 ID에 드는
것") required for it.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import assert_never

from mdcontract.enums import DocType
from mdcontract.layout import read_config
from pydantic import JsonValue

import mda
from mda.digest import is_sha256_hex
from mda.extract import ExtractOptions, Extractor
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.extract.replay import ReplayExtractor

REPO_ROOT = Path(mda.__file__).resolve().parent.parent
DEFAULT_REPLAY_DIR = Path("tests") / "replay"
DEFAULT_MAX_LONG_EDGE = 2296


class ConfigError(ValueError):
    pass


class ExtractorKind(StrEnum):
    REPLAY = "replay"
    FAKE = "fake"


KEYS_FOR = {
    ExtractorKind.REPLAY: frozenset({"extractor", "max_long_edge", "prompt", "replay_dir"}),
    ExtractorKind.FAKE: frozenset(
        {"extractor", "max_long_edge", "prompt", "fake_default", "fake_outcomes"}
    ),
}


@dataclass(frozen=True)
class AppConfig:
    content: dict[str, JsonValue]
    config_id: str
    extractor: ExtractorKind
    max_long_edge: int
    replay_dir: Path | None = None
    fake_default: FakeOutcome = FakeOutcome.SUCCESS
    fake_outcomes: dict[str, FakeOutcome] = field(default_factory=dict)

    def options(self, doc_type_hint: DocType | None) -> ExtractOptions:
        return ExtractOptions(doc_type_hint=doc_type_hint, max_long_edge=self.max_long_edge)


def canonical_json(content: Mapping[str, JsonValue]) -> bytes:
    return json.dumps(
        content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def compute_config_id(content: Mapping[str, JsonValue]) -> str:
    return hashlib.sha256(canonical_json(content)).hexdigest()


def _config_id(content: Mapping[str, JsonValue]) -> str:
    try:
        return compute_config_id(content)
    except ValueError as error:
        # NaN and the infinities are not JSON numbers.
        raise ConfigError(f"the configuration is not plain JSON: {error}") from error


def _outcome(value: JsonValue, key: str) -> FakeOutcome:
    if not isinstance(value, str) or value not in {o.value for o in FakeOutcome}:
        names = ", ".join(o.value for o in FakeOutcome)
        raise ConfigError(f"{key} must be one of {names}")
    return FakeOutcome(value)


def parse_config(content: dict[str, JsonValue]) -> AppConfig:
    kind_value = content.get("extractor")
    # The type is checked before the value: a list or an object cannot be looked up
    # in a set.
    if not isinstance(kind_value, str) or kind_value not in {k.value for k in ExtractorKind}:
        raise ConfigError("extractor must be one of " + ", ".join(k.value for k in ExtractorKind))
    kind = ExtractorKind(kind_value)
    unknown = sorted(set(content) - KEYS_FOR[kind])
    if unknown:
        raise ConfigError(f"unknown keys for extractor {kind.value}: {unknown}")
    edge = content.get("max_long_edge", DEFAULT_MAX_LONG_EDGE)
    if not isinstance(edge, int) or isinstance(edge, bool) or edge < 1:
        raise ConfigError("max_long_edge must be a positive integer")
    prompt = content.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        raise ConfigError("prompt must be text")
    match kind:
        case ExtractorKind.REPLAY:
            raw_dir = content.get("replay_dir", str(DEFAULT_REPLAY_DIR))
            if not isinstance(raw_dir, str) or not raw_dir:
                raise ConfigError("replay_dir must be a folder path")
            replay_dir = Path(raw_dir)
            if not replay_dir.is_absolute():
                replay_dir = REPO_ROOT / replay_dir
            return AppConfig(content, _config_id(content), kind, edge, replay_dir=replay_dir)
        case ExtractorKind.FAKE:
            default = _outcome(content.get("fake_default", "success"), "fake_default")
            table = content.get("fake_outcomes", {})
            if not isinstance(table, dict):
                raise ConfigError("fake_outcomes must be an object")
            for key in table:
                if not is_sha256_hex(key):
                    raise ConfigError(
                        f"fake_outcomes key {key!r} is not a page-list hash"
                        " (64 lowercase hex digits)"
                    )
            outcomes = {
                key: _outcome(value, f"fake_outcomes[{key}]") for key, value in table.items()
            }
            return AppConfig(
                content,
                _config_id(content),
                kind,
                edge,
                fake_default=default,
                fake_outcomes=outcomes,
            )
        case _:
            assert_never(kind)


def load_config(path: Path) -> AppConfig:
    try:
        content = read_config(path)
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read the config file: {error}") from error
    return parse_config(content)


def build_extractor(config: AppConfig) -> Extractor:
    match config.extractor:
        case ExtractorKind.REPLAY:
            if config.replay_dir is None:
                raise ConfigError("replay_dir missing")
            return ReplayExtractor(config.replay_dir)
        case ExtractorKind.FAKE:
            return FakeExtractor(default=config.fake_default, by_pages=config.fake_outcomes)
        case _:
            assert_never(config.extractor)
