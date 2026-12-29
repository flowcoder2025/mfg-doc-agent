"""The local extractor's configuration keys and ID (T-LOCAL 3), the starting
configuration in docs/, the frozen texts, and what ``build_local`` checks before a model
is touched. Nothing here needs the ``local`` extra or the weights."""

import hashlib
import importlib.metadata
import json
import re
import time
from pathlib import Path

import mdcontract
import pytest
from pydantic import JsonValue

from mda.config import (
    LOCAL_KEYS,
    ConfigError,
    ExtractorKind,
    build_extractor,
    load_config,
    model_output_schema,
    parse_config,
    require_environment,
)
from mda.extract import external, runner_mlx
from mda.extract.local import LocalExtractor, ordered_schema
from tests.local_support import (
    LOCAL_START,
    Answer,
    FakeRunner,
    broken,
    local_content,
    make_snapshot,
)
from tests.samples import png

START_ID = "b3f7fb056499452512ffd9d0a808c466ba745158a561b1c7838ca6df7e64f3c4"
# Each version of the local texts is frozen once written: the hash pins the bytes that the
# configuration ID's "local_prompt_version" stands for.
FROZEN_TEXTS = {
    "local_v1_second.md": "dabf2afc4cd8a209a0748d993cd1a43db78df77efd321ea02c3e5a6daf232416",
    "local_v1_shape.md": "abdab3ead5395b01125799548a0894d8db57df2cca328951bbc3f5f0f66f6604",
    "local_v1_third.md": "cffe2f111647b8b797d7a5fe5a3dad09cc283c72a616165f11231aae6bec3afd",
}
VERSIONS: dict[str, JsonValue] = {
    "mlx-vlm": "0.8.0",
    "mlx": "0.32.4",
    "transformers": "5.24.0",
    "llguidance": "1.9.1",
}
QUANT: dict[str, JsonValue] = {"bits": 4, "group_size": 64, "mode": "affine"}


def test_the_starting_configuration_in_docs_has_the_pinned_id() -> None:
    config = load_config(LOCAL_START)
    assert config.config_id == START_ID
    assert config.extractor is ExtractorKind.LOCAL
    assert set(config.content) == LOCAL_KEYS
    assert config.local is not None
    assert config.local.runner_versions == VERSIONS
    assert (config.local.prompt_version, config.local.local_prompt_version) == ("v2", "v1")
    assert (config.max_long_edge, config.local.image_tokens) == (2296, 1120)
    assert config.local.max_tokens == 12000
    assert config.local.contract_version == mdcontract.__version__


def test_the_local_extractor_costs_nothing_and_needs_no_environment() -> None:
    config = parse_config(local_content())
    assert not config.billable
    assert config.external is None
    require_environment(config, {})


def test_t_local_3_every_key_is_required_and_no_other_is_allowed() -> None:
    for key in sorted(LOCAL_KEYS - {"extractor"}):
        smaller = local_content()
        del smaller[key]
        with pytest.raises(ConfigError, match=key):
            parse_config(smaller)
    for key in ("temperature", "prompt", "provider", "sdk_version", "replay_dir", "weights"):
        with pytest.raises(ConfigError, match="unknown keys"):
            parse_config(local_content(**{key: "x"}))


def test_t_local_3_each_value_changes_the_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-LOCAL 3: 가중치의 판, 줄인 방식, 실행기 판, 그림 토큰, 지시문 판 둘, 출력 상한을
    각각 바꾸면 ID가 바뀐다."""
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    for path in external.PROMPTS_DIR.iterdir():
        text = path.read_text(encoding="utf-8")
        (prompts / path.name).write_text(text, encoding="utf-8")
        if path.name.startswith("local_v1_"):
            copy = prompts / path.name.replace("local_v1_", "local_v2_")
            copy.write_text(text, encoding="utf-8")
    monkeypatch.setattr(external, "PROMPTS_DIR", prompts)
    monkeypatch.setattr("mda.extract.local.PROMPTS_DIR", prompts)
    other_versions: list[JsonValue] = [VERSIONS | {name: "9.9.9"} for name in VERSIONS]
    changes: list[dict[str, JsonValue]] = [
        *[{"runner_versions": versions} for versions in other_versions],
        {"model_id": "mlx-community/another-model"},
        {"weights_revision": "0" * 40},
        {"quantization": QUANT | {"bits": 8}},
        {"quantization": QUANT | {"group_size": 32}},
        {"quantization": QUANT | {"mode": "mxfp4"}},
        {"prompt_version": "v1"},
        {"local_prompt_version": "v2"},
        {"max_long_edge": 1624},
        {"image_tokens": 560},
        {"max_tokens": 8000},
    ]
    ids = {parse_config(local_content(**change)).config_id for change in changes}
    assert len(ids) == len(changes)
    assert START_ID not in ids
    # The three keys with one allowed value are part of the ID as well.
    assert {key for change in changes for key in change} | {
        "extractor",
        "runner",
        "output_format",
        "thinking",
        "contract_version",
    } == LOCAL_KEYS
    reordered = dict(reversed(list(local_content().items())))
    assert parse_config(reordered).config_id == START_ID


@pytest.mark.parametrize(
    "change",
    [
        {"runner": "llama.cpp"},
        {"runner_versions": "0.8.0"},
        {"runner_versions": {k: v for k, v in VERSIONS.items() if k != "mlx"}},
        {"runner_versions": VERSIONS | {"numpy": "2.5.5"}},
        {"runner_versions": VERSIONS | {"mlx": ""}},
        {"runner_versions": VERSIONS | {"mlx": 0.32}},
        {"model_id": "gemma"},
        {"model_id": "a/b/c"},
        {"model_id": "../weights"},
        {"model_id": "/absolute/path"},
        {"model_id": "org/name\n"},
        {"weights_revision": "main"},
        {"weights_revision": "73BCF09092AA277861D5A191B989B666F7F32E8F"},
        {"weights_revision": "73bcf09"},
        {"weights_revision": "0" * 40 + "\n"},
        {"quantization": "4bit"},
        {"quantization": {"bits": 4, "group_size": 64}},
        {"quantization": QUANT | {"extra": 1}},
        {"quantization": QUANT | {"bits": "4"}},
        {"quantization": QUANT | {"bits": True}},
        {"quantization": QUANT | {"group_size": 0}},
        {"quantization": QUANT | {"mode": ""}},
        {"prompt_version": "v99"},
        {"prompt_version": "local_v1_shape"},
        {"local_prompt_version": "v99"},
        {"local_prompt_version": 1},
        {"max_long_edge": 0},
        {"max_long_edge": 2297},
        {"image_tokens": 100},
        {"image_tokens": "1120"},
        {"image_tokens": 2240},
        {"output_format": "text"},
        {"thinking": "on"},
        {"thinking": False},
        {"max_tokens": 0},
        {"max_tokens": 128_001},
        {"max_tokens": 1.5},
        {"contract_version": "9.9.9"},
    ],
)
def test_t_local_3_values_of_another_form_are_refused(change: dict[str, JsonValue]) -> None:
    (key,) = change
    with pytest.raises(ConfigError, match=key):
        parse_config(local_content(**change))


def test_the_local_texts_are_frozen_and_named_by_version() -> None:
    found = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in external.PROMPTS_DIR.iterdir()
        if p.name.startswith("local_")
    }
    assert found == FROZEN_TEXTS
    assert all(
        "\u2014" not in (external.PROMPTS_DIR / n).read_text(encoding="utf-8") for n in found
    )


# --- build_local -------------------------------------------------------------------------


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The versions that seem to be installed: those of the starting configuration."""
    versions = {name: str(version) for name, version in VERSIONS.items()}

    def version(name: str) -> str:
        if name not in versions:
            raise importlib.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(importlib.metadata, "version", version)
    return versions


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    return tmp_path / "hub"


def test_build_makes_the_extractor_without_loading(
    installed: dict[str, str], hub: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_snapshot(hub, local_content())

    def load(self: runner_mlx.MlxRunner) -> None:
        raise AssertionError("loaded")

    monkeypatch.setattr(runner_mlx.MlxRunner, "load", load)
    assert isinstance(build_extractor(parse_config(local_content())), LocalExtractor)


def test_the_runner_gets_the_configured_values_and_the_reordered_schema(
    installed: dict[str, str], hub: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make_snapshot(hub, local_content())
    given: list[object] = []

    class Runner:
        def __init__(self, *values: object) -> None:
            given.extend(values)

    monkeypatch.setattr(runner_mlx, "MlxRunner", Runner)
    build_extractor(parse_config(local_content(max_tokens=77, image_tokens=560)))
    model_id, weights, schema, max_tokens, image_tokens = given
    assert (model_id, weights) == (local_content()["model_id"], folder)
    assert (max_tokens, image_tokens) == (77, 560)
    # Text comparison: the order of the keys counts here.
    assert json.dumps(schema) == json.dumps(ordered_schema(model_output_schema()))


@pytest.mark.parametrize("name", sorted(VERSIONS))
def test_another_or_a_missing_package_version_is_a_config_error(
    installed: dict[str, str], hub: Path, name: str
) -> None:
    make_snapshot(hub, local_content())
    config = parse_config(local_content())
    installed[name] = "0.0.1"
    with pytest.raises(ConfigError, match=rf"{name} \S+ is not the installed 0\.0\.1.*--extra"):
        build_extractor(config)
    del installed[name]
    with pytest.raises(ConfigError, match=f"{name} is not installed.*--extra local"):
        build_extractor(config)


def test_missing_weights_are_a_config_error_that_says_how_to_get_them(
    installed: dict[str, str], hub: Path
) -> None:
    content = local_content()
    make_snapshot(hub, content | {"weights_revision": "0" * 40})
    with pytest.raises(ConfigError, match="hf download") as caught:
        build_extractor(parse_config(content))
    assert str(content["model_id"]) in str(caught.value)
    assert str(content["weights_revision"]) in str(caught.value)


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"quantization": QUANT | {"bits": 8}}),
        json.dumps({"quantization": QUANT | {"model.layers.0": {"bits": 8}}}),
        json.dumps({"model_type": "gemma4_unified"}),
        "[]",
        "{",
        None,
    ],
)
def test_other_weights_are_a_config_error(
    installed: dict[str, str], hub: Path, text: str | None
) -> None:
    folder = make_snapshot(hub, local_content())
    if text is None:
        (folder / "config.json").unlink()
    else:
        (folder / "config.json").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=r"quantization|config\.json"):
        build_extractor(parse_config(local_content()))


@pytest.mark.parametrize("name", ["modeling_x.py", "code/deep/processing_x.py", "UPPER.PY"])
def test_weights_with_python_code_are_a_config_error(
    installed: dict[str, str], hub: Path, name: str
) -> None:
    folder = make_snapshot(hub, local_content())
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    # Files that are not code pass, in a sub-folder too.
    path.with_suffix(".json").write_text("{}", encoding="utf-8")
    (folder / "chat_template.jinja").write_text("py", encoding="utf-8")
    config = parse_config(local_content())
    assert isinstance(build_extractor(config), LocalExtractor)
    path.write_text("print()", encoding="utf-8")
    with pytest.raises(ConfigError, match=f"holds Python code: {name}"):
        build_extractor(config)


FIRST_SHARD = "model-00001-of-00002.safetensors"
SECOND_SHARD = "model-00002-of-00002.safetensors"
INDEX = "model.safetensors.index.json"


@pytest.mark.parametrize(
    "problem", ["a file gone", "a broken link", "no weight map", "not JSON", "no index, no file"]
)
def test_incomplete_weights_are_a_config_error(
    installed: dict[str, str], hub: Path, problem: str
) -> None:
    folder = make_snapshot(hub, local_content())
    config = parse_config(local_content())
    assert isinstance(build_extractor(config), LocalExtractor)
    missing = INDEX
    match problem:
        case "a file gone":
            (folder / SECOND_SHARD).unlink()
            missing = SECOND_SHARD
        case "a broken link":
            (folder / FIRST_SHARD).unlink()
            (folder / FIRST_SHARD).symlink_to(hub / "blobs" / "gone")
            missing = FIRST_SHARD
        case "no weight map":
            (folder / INDEX).write_text("{}", encoding="utf-8")
        case "not JSON":
            (folder / INDEX).write_text("{", encoding="utf-8")
        case _:
            for name in (INDEX, FIRST_SHARD, SECOND_SHARD):
                (folder / name).unlink()
            missing = "*.safetensors"
    with pytest.raises(ConfigError, match=f"missing: {re.escape(missing)}; .*hf download"):
        build_extractor(config)


def test_weights_in_one_file_need_no_index(installed: dict[str, str], hub: Path) -> None:
    folder = make_snapshot(hub, local_content())
    for name in (INDEX, FIRST_SHARD, SECOND_SHARD):
        (folder / name).unlink()
    (folder / "model.safetensors").write_bytes(b"")
    assert isinstance(build_extractor(parse_config(local_content())), LocalExtractor)


@pytest.mark.parametrize(
    "name", ["consolidated.safetensors", "x-consolidated.safetensors", "._model.safetensors"]
)
def test_a_file_the_library_leaves_out_is_no_weight_file(
    installed: dict[str, str], hub: Path, name: str
) -> None:
    """mlx-vlm leaves out a name that ends in the first one and, as ``glob`` does, one that
    starts with a dot (macOS writes such files next to the real ones)."""
    folder = make_snapshot(hub, local_content())
    for gone in (INDEX, FIRST_SHARD, SECOND_SHARD):
        (folder / gone).unlink()
    (folder / name).write_bytes(b"")
    config = parse_config(local_content())
    with pytest.raises(ConfigError, match=r"missing: \*\.safetensors; .*hf download"):
        build_extractor(config)
    (folder / "model.safetensors").write_bytes(b"")
    assert isinstance(build_extractor(config), LocalExtractor)


# --- the built extractor uses the configured values --------------------------------------


@pytest.fixture
def fake(installed: dict[str, str], hub: Path, monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    """What ``build_local`` gets for a runner: one that is always refused."""
    make_snapshot(hub, local_content())
    runner = FakeRunner([Answer(broken())] * 3)

    def make(*values: object) -> FakeRunner:
        return runner

    monkeypatch.setattr(runner_mlx, "MlxRunner", make)
    return runner


def read_with(**changes: JsonValue) -> None:
    """One page of the pack's size through the extractor of a changed configuration, with
    the options the job layer takes from it."""
    config = parse_config(local_content(**changes))
    build_extractor(config).extract([png((1624, 2296), 1)], config.options(None))


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_the_configured_prompt_is_sent(fake: FakeRunner, version: str) -> None:
    read_with(prompt_version=version)
    assert all(
        call[0].text.startswith(external.load_prompt(version).rstrip("\n")) for call in fake.calls
    )
    assert external.load_prompt("v1")[:4000] != external.load_prompt("v2")[:4000]


def test_the_configured_local_texts_are_sent(
    fake: FakeRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    marks = {"shape": "{{SCHEMA}}", "second": "{{PROBLEMS}}", "third": "{{PROBLEMS}}"}
    for part, mark in marks.items():
        text = f"other {part} text {mark}"
        (prompts / f"local_v2_{part}.md").write_text(text, encoding="utf-8")
        first = external.PROMPTS_DIR / f"local_v1_{part}.md"
        (prompts / first.name).write_bytes(first.read_bytes())
    monkeypatch.setattr("mda.extract.local.PROMPTS_DIR", prompts)
    read_with(local_prompt_version="v2")
    first_call, second_call, third_call = fake.calls
    assert "other shape text {" in first_call[0].text
    assert second_call[2].text.startswith("other second text - ")
    assert "other third text - " in third_call[0].text


def test_the_built_extractor_gives_a_document_900_seconds(fake: FakeRunner) -> None:
    before = time.monotonic()
    read_with()
    after = time.monotonic()
    assert before + 900 <= fake.deadlines[0] <= after + 900


@pytest.mark.parametrize(("edge", "size"), [(1624, (1148, 1623)), (2296, (1624, 2296))])
def test_the_configured_image_size_reaches_the_runner(
    fake: FakeRunner, edge: int, size: tuple[int, int]
) -> None:
    assert parse_config(local_content(max_long_edge=edge)).options(None).max_long_edge == edge
    read_with(max_long_edge=edge)
    assert [(i.width, i.height) for i in fake.images[0]] == [size]


def test_where_the_weights_are_looked_for(tmp_path: Path) -> None:
    one, two, three = (str(tmp_path / n) for n in ("one", "two", "three"))
    everything = {"HF_HUB_CACHE": one, "HF_HOME": two, "XDG_CACHE_HOME": three}
    assert runner_mlx.hub_cache(everything) == tmp_path / "one"
    assert runner_mlx.hub_cache(everything | {"HF_HUB_CACHE": ""}) == tmp_path / "two" / "hub"
    assert runner_mlx.hub_cache({"XDG_CACHE_HOME": three}) == (
        tmp_path / "three" / "huggingface" / "hub"
    )
    assert runner_mlx.hub_cache({}) == Path.home() / ".cache" / "huggingface" / "hub"
