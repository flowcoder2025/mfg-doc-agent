"""The extractor configuration file (``--config``) and the configuration ID.

The file is one JSON object (``mdcontract.layout.read_config``). ``config_id`` is
the SHA-256 (lowercase hex) of the object written as canonical JSON: keys
sorted, separators ``,`` and ``:`` without spaces, non-ASCII characters kept,
UTF-8. Two files with the same content in another key order or layout have the
same ID; any changed value gives another ID (docs/JOBS.md).

Keys this work item knows (any other key is an error):

``extractor``      required: ``replay``, ``fake``, ``external`` or ``local``
``max_long_edge``  optional positive integer, default ``DEFAULT_MAX_LONG_EDGE``;
                   passed to the extractor as ``ExtractOptions.max_long_edge``
``prompt``         optional text, recorded only (the replay and fake extractors
                   use no prompt; not allowed for ``external`` and ``local``)
``replay_dir``     ``replay`` only, optional: the store folder, absolute or
                   relative to the repository root; default ``tests/replay``
``fake_default``   ``fake`` only, optional outcome name, default ``success``
``fake_outcomes``  ``fake`` only, optional object: page-list hash
                   (``mda.extract.replay.replay_key``, 64 lowercase hex digits;
                   anything else is refused) to outcome name

A value that is not plain JSON (NaN, Infinity) is an error (``ConfigError``).

For ``extractor: external`` every key of plan 5.1 ("구성 ID에 드는 것") that applies
is required, and no other key is allowed (docs/EXTERNAL.md):

``provider``          ``anthropic`` (the provider layer)
``base_url``          the provider's address, ``https://<host>`` (``http`` only on a
                      loopback host, for tests)
``model_id``          a model with prices in ``mda.cost.PRICES_PER_MILLION``
``sdk_version``       the runner's version: must equal the installed ``anthropic``
``prompt_version``    ``v1``, ``v2`` ...: ``mda/extract/prompts/<version>.md``
``max_long_edge``     the image size knob, 1 to 2296 (``mda.extract.images``)
``effort``            thinking depth: low, medium, high, xhigh or max
``max_tokens``        the output token limit, 1 to 128000
``contract_version``  the shape's version: must equal the installed ``mdcontract``

The key (``ANTHROPIC_API_KEY``) and the cost ledger (``MDA_COST_LEDGER``) come from
the environment only, never from this file (``require_environment``).

For ``extractor: local`` every key is required too, and no other key is allowed
(docs/local.md):

``runner``                ``mlx-vlm``
``runner_versions``       the version of each of ``mlx-vlm``, ``mlx``, ``transformers`` and
                          ``llguidance``
``model_id``              ``<organisation>/<name>`` on Hugging Face
``weights_revision``      the weights' commit, 40 lowercase hex digits
``quantization``          ``{"bits": 4, "group_size": 64, "mode": "affine"}``, as in the
                          weights' ``config.json``
``prompt_version``        ``v1``, ``v2`` ...: the same files as for ``external``
``local_prompt_version``  ``v1`` ...: ``mda/extract/prompts/local_<version>_*.md``
``max_long_edge``         the image size knob, 1 to 2296
``image_tokens``          the most image tokens for a page: 70, 140, 280, 560 or 1120
``output_format``         ``json_schema``
``thinking``              ``off``
``max_tokens``            the output token limit, 1 to 128000
``contract_version``      must equal the installed ``mdcontract``

The form of these values is checked everywhere (``parse_config``); that the packages and
the weights are there and are the ones named is checked when the extractor is made
(``build_local``). The local extractor costs nothing and needs no key and no ledger.
"""

import hashlib
import importlib.metadata
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import assert_never

import mdcontract
from mdcontract.enums import DocType
from mdcontract.layout import read_config
from pydantic import JsonValue

import mda
from mda.cost import CostLedger, LedgerError, is_priced
from mda.digest import is_sha256_hex
from mda.extract import ExtractOptions, Extractor, runner_mlx
from mda.extract.external import ExternalExtractor, load_prompt
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.extract.local import LocalExtractor, load_local_texts, ordered_schema
from mda.extract.provider_anthropic import (
    PROVIDER,
    AnthropicLayer,
    Effort,
    RequestSettings,
    base_url_host,
    effort_value,
    refused_variables,
)
from mda.extract.replay import ReplayExtractor

REPO_ROOT = Path(mda.__file__).resolve().parent.parent
DEFAULT_REPLAY_DIR = Path("tests") / "replay"
DEFAULT_MAX_LONG_EDGE = 2296
MAX_OUTPUT_TOKENS = 128_000
API_KEY_ENV = "ANTHROPIC_API_KEY"
SDK_DISTRIBUTION = "anthropic"
# The contract's model output schema, sent to the provider unchanged (plan 5.10).
MODEL_OUTPUT_SCHEMA = (
    Path(mdcontract.__file__).resolve().parent.parent / "schemas" / "model_output.schema.json"
)


class ConfigError(ValueError):
    pass


class ExtractorKind(StrEnum):
    REPLAY = "replay"
    FAKE = "fake"
    EXTERNAL = "external"
    LOCAL = "local"


EXTERNAL_KEYS = frozenset(
    {
        "extractor",
        "provider",
        "base_url",
        "model_id",
        "sdk_version",
        "prompt_version",
        "max_long_edge",
        "effort",
        "max_tokens",
        "contract_version",
    }
)

LOCAL_KEYS = frozenset(
    {
        "extractor",
        "runner",
        "runner_versions",
        "model_id",
        "weights_revision",
        "quantization",
        "prompt_version",
        "local_prompt_version",
        "max_long_edge",
        "image_tokens",
        "output_format",
        "thinking",
        "max_tokens",
        "contract_version",
    }
)
QUANTIZATION_KEYS = frozenset({"bits", "group_size", "mode"})
IMAGE_TOKEN_COUNTS = (70, 140, 280, 560, 1120)
OUTPUT_FORMAT = "json_schema"
THINKING = "off"
WEIGHTS_REVISION_RE = re.compile(r"[0-9a-f]{40}")

KEYS_FOR = {
    ExtractorKind.REPLAY: frozenset({"extractor", "max_long_edge", "prompt", "replay_dir"}),
    ExtractorKind.FAKE: frozenset(
        {"extractor", "max_long_edge", "prompt", "fake_default", "fake_outcomes"}
    ),
    ExtractorKind.EXTERNAL: EXTERNAL_KEYS,
    ExtractorKind.LOCAL: LOCAL_KEYS,
}


@dataclass(frozen=True)
class ExternalConfig:
    """The external extractor's part of the configuration (every key required)."""

    provider: str
    base_url: str
    provider_host: str
    model_id: str
    sdk_version: str
    prompt_version: str
    effort: Effort
    max_tokens: int
    contract_version: str


@dataclass(frozen=True)
class LocalConfig:
    """The local extractor's part of the configuration (every key required)."""

    runner_versions: dict[str, str]
    model_id: str
    weights_revision: str
    quantization: dict[str, JsonValue]
    prompt_version: str
    local_prompt_version: str
    image_tokens: int
    max_tokens: int
    contract_version: str


@dataclass(frozen=True)
class AppConfig:
    content: dict[str, JsonValue]
    config_id: str
    extractor: ExtractorKind
    max_long_edge: int
    replay_dir: Path | None = None
    fake_default: FakeOutcome = FakeOutcome.SUCCESS
    fake_outcomes: dict[str, FakeOutcome] = field(default_factory=dict)
    external: ExternalConfig | None = None
    local: LocalConfig | None = None

    @property
    def billable(self) -> bool:
        """Calls cost money: the job layer checks the cap and writes the ledger."""
        return self.extractor is ExtractorKind.EXTERNAL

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


def _text(content: Mapping[str, JsonValue], key: str) -> str:
    value = content.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{key} must be text")
    return value


def _whole(content: Mapping[str, JsonValue], key: str, low: int, high: int) -> int:
    value = content.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ConfigError(f"{key} must be a whole number from {low} to {high}")
    return value


def installed_sdk_version() -> str:
    return importlib.metadata.version(SDK_DISTRIBUTION)


def _external(content: Mapping[str, JsonValue]) -> ExternalConfig:
    """Check the external extractor's keys: all present, each value valid, and the
    runner and contract versions equal to the installed ones (so the configuration
    ID describes what runs)."""
    missing = sorted(EXTERNAL_KEYS - set(content))
    if missing:
        raise ConfigError(f"missing keys for extractor external: {missing}")
    provider = _text(content, "provider")
    if provider != PROVIDER:
        raise ConfigError(f"provider must be {PROVIDER}")
    base_url = _text(content, "base_url")
    try:
        host = base_url_host(base_url)
    except ValueError as error:
        raise ConfigError(f"base_url: {error}") from error
    model_id = _text(content, "model_id")
    if not is_priced(model_id):
        raise ConfigError(f"model_id {model_id!r} has no prices in mda.cost")
    sdk_version = _text(content, "sdk_version")
    installed = installed_sdk_version()
    if sdk_version != installed:
        raise ConfigError(
            f"sdk_version {sdk_version} is not the installed {SDK_DISTRIBUTION} {installed}"
        )
    prompt_version = _text(content, "prompt_version")
    try:
        load_prompt(prompt_version)
    except ValueError as error:
        raise ConfigError(f"prompt_version: {error}") from error
    try:
        effort = effort_value(_text(content, "effort"))
    except ValueError as error:
        raise ConfigError(str(error)) from error
    max_tokens = _whole(content, "max_tokens", 1, MAX_OUTPUT_TOKENS)
    contract_version = _text(content, "contract_version")
    if contract_version != mdcontract.__version__:
        raise ConfigError(
            f"contract_version {contract_version} is not the installed contract"
            f" {mdcontract.__version__}"
        )
    _whole(content, "max_long_edge", 1, DEFAULT_MAX_LONG_EDGE)
    return ExternalConfig(
        provider=provider,
        base_url=base_url,
        provider_host=host,
        model_id=model_id,
        sdk_version=sdk_version,
        prompt_version=prompt_version,
        effort=effort,
        max_tokens=max_tokens,
        contract_version=contract_version,
    )


def _fixed(content: Mapping[str, JsonValue], key: str, only: str) -> None:
    if content.get(key) != only:
        raise ConfigError(f"{key} must be {only}")


def _runner_versions(content: Mapping[str, JsonValue]) -> dict[str, str]:
    value = content.get("runner_versions")
    names = ", ".join(runner_mlx.RUNNER_PACKAGES)
    if not isinstance(value, dict) or set(value) != set(runner_mlx.RUNNER_PACKAGES):
        raise ConfigError(f"runner_versions must name exactly {names}")
    versions: dict[str, str] = {}
    for name, version in value.items():
        if not isinstance(version, str) or not version:
            raise ConfigError(f"runner_versions: {name} must be text")
        versions[name] = version
    return versions


def _quantization(content: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    value = content.get("quantization")
    if not isinstance(value, dict) or set(value) != QUANTIZATION_KEYS:
        raise ConfigError(f"quantization must have exactly {sorted(QUANTIZATION_KEYS)}")
    try:
        _whole(value, "bits", 1, 32)
        _whole(value, "group_size", 1, 4096)
        _text(value, "mode")
    except ConfigError as error:
        raise ConfigError(f"quantization: {error}") from error
    return value


def _local(content: Mapping[str, JsonValue]) -> LocalConfig:
    """Check the local extractor's keys: all present and each value of its form. Nothing
    here looks at the installed runner or the weights (``build_local`` does)."""
    missing = sorted(LOCAL_KEYS - set(content))
    if missing:
        raise ConfigError(f"missing keys for extractor local: {missing}")
    _fixed(content, "runner", runner_mlx.RUNNER)
    versions = _runner_versions(content)
    model_id = _text(content, "model_id")
    if runner_mlx.MODEL_ID_RE.fullmatch(model_id) is None:
        raise ConfigError(f"model_id {model_id!r} is not <organisation>/<name>")
    revision = _text(content, "weights_revision")
    if WEIGHTS_REVISION_RE.fullmatch(revision) is None:
        raise ConfigError("weights_revision must be 40 lowercase hex digits")
    quantization = _quantization(content)
    prompt_version = _text(content, "prompt_version")
    local_prompt_version = _text(content, "local_prompt_version")
    try:
        load_prompt(prompt_version)
    except ValueError as error:
        raise ConfigError(f"prompt_version: {error}") from error
    try:
        load_local_texts(local_prompt_version)
    except ValueError as error:
        raise ConfigError(f"local_prompt_version: {error}") from error
    _whole(content, "max_long_edge", 1, DEFAULT_MAX_LONG_EDGE)
    image_tokens = _whole(content, "image_tokens", 1, max(IMAGE_TOKEN_COUNTS))
    if image_tokens not in IMAGE_TOKEN_COUNTS:
        raise ConfigError(f"image_tokens must be one of {list(IMAGE_TOKEN_COUNTS)}")
    _fixed(content, "output_format", OUTPUT_FORMAT)
    _fixed(content, "thinking", THINKING)
    max_tokens = _whole(content, "max_tokens", 1, MAX_OUTPUT_TOKENS)
    contract_version = _text(content, "contract_version")
    if contract_version != mdcontract.__version__:
        raise ConfigError(
            f"contract_version {contract_version} is not the installed contract"
            f" {mdcontract.__version__}"
        )
    return LocalConfig(
        runner_versions=versions,
        model_id=model_id,
        weights_revision=revision,
        quantization=quantization,
        prompt_version=prompt_version,
        local_prompt_version=local_prompt_version,
        image_tokens=image_tokens,
        max_tokens=max_tokens,
        contract_version=contract_version,
    )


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
        case ExtractorKind.EXTERNAL:
            external = _external(content)
            return AppConfig(content, _config_id(content), kind, edge, external=external)
        case ExtractorKind.LOCAL:
            local = _local(content)
            return AppConfig(content, _config_id(content), kind, edge, local=local)
        case _:
            assert_never(kind)


def load_config(path: Path) -> AppConfig:
    try:
        content = read_config(path)
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read the config file: {error}") from error
    return parse_config(content)


def require_environment(config: AppConfig, environ: Mapping[str, str] | None = None) -> None:
    """For a billable configuration: the key is in ``ANTHROPIC_API_KEY``, neither
    ``ANTHROPIC_CUSTOM_HEADERS`` nor ``ANTHROPIC_LOG`` is set, and the cost ledger
    named by ``MDA_COST_LEDGER`` exists, opens and reads. Raises ``ConfigError``
    (whose text holds no key). Other configurations need nothing."""
    if not config.billable:
        return
    env = os.environ if environ is None else environ
    key = env.get(API_KEY_ENV, "")
    if not key:
        raise ConfigError(f"the external extractor needs {API_KEY_ENV} in the environment")
    if any(c.isspace() for c in key):
        raise ConfigError(f"{API_KEY_ENV} holds white space")
    refused = refused_variables(env)
    if refused:
        raise ConfigError(
            f"{', '.join(refused)} set (SDK headers or SDK and HTTP logging); unset it to use"
            " the external extractor"
        )
    try:
        CostLedger.from_env(env).total()
    except LedgerError as error:
        raise ConfigError(f"cost ledger: {error}") from error


def model_output_schema() -> dict[str, object]:
    """The contract's model output schema file, parsed and otherwise unchanged."""
    try:
        data = json.loads(MODEL_OUTPUT_SCHEMA.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"the model output schema cannot be read: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError("the model output schema is not a JSON object")
    return data


def build_external(config: AppConfig) -> ExternalExtractor:
    """The external extractor for ``config``, with the key from ``ANTHROPIC_API_KEY``."""
    external = config.external
    if external is None:
        raise ConfigError("not an external configuration")
    require_environment(config)
    settings = RequestSettings(
        model_id=external.model_id, max_tokens=external.max_tokens, effort=external.effort
    )
    try:
        layer = AnthropicLayer(os.environ[API_KEY_ENV], external.base_url, settings)
        prompt = load_prompt(external.prompt_version)
    except (KeyError, ValueError) as error:
        raise ConfigError(f"the external extractor cannot start: {error}") from error
    return ExternalExtractor(layer, prompt, model_output_schema())


def build_local(config: AppConfig) -> LocalExtractor:
    """The local extractor for ``config``, once the installed packages, the weights'
    folder and their quantization are the ones it names. The model is not loaded here."""
    local = config.local
    if local is None:
        raise ConfigError("not a local configuration")
    schema = model_output_schema()
    try:
        runner_mlx.check_installed(local.runner_versions)
        folder = runner_mlx.snapshot_folder(local.model_id, local.weights_revision)
        runner_mlx.check_quantization(folder, local.quantization)
        prompt = load_prompt(local.prompt_version)
        texts = load_local_texts(local.local_prompt_version)
    except ValueError as error:
        raise ConfigError(f"the local extractor cannot start: {error}") from error
    runner = runner_mlx.MlxRunner(
        local.model_id, folder, ordered_schema(schema), local.max_tokens, local.image_tokens
    )
    return LocalExtractor(runner, prompt, texts, schema)


def build_extractor(config: AppConfig) -> Extractor:
    match config.extractor:
        case ExtractorKind.REPLAY:
            if config.replay_dir is None:
                raise ConfigError("replay_dir missing")
            return ReplayExtractor(config.replay_dir)
        case ExtractorKind.FAKE:
            return FakeExtractor(default=config.fake_default, by_pages=config.fake_outcomes)
        case ExtractorKind.EXTERNAL:
            return build_external(config)
        case ExtractorKind.LOCAL:
            return build_local(config)
        case _:
            assert_never(config.extractor)
