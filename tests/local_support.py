"""Shared pieces of the local extractor's tests: a clock that moves only when told, a
runner that answers from a script, the starting configuration, a snapshot folder without
weights, and answers with known problems.

No test here needs the ``local`` extra: nothing imports ``mlx``.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mdcontract.enums import DocType
from pydantic import JsonValue

from mda.config import model_output_schema
from mda.extract.external import load_prompt
from mda.extract.fake import model_text
from mda.extract.images import SentImage
from mda.extract.local import (
    LIMIT_SECONDS,
    Generated,
    ImageUse,
    LocalExtractor,
    StopReason,
    Turn,
    load_local_texts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_START = REPO_ROOT / "docs" / "local_start.json"
MODEL = "mlx-community/gemma-4-12B-it-4bit"
INPUT_TOKENS = 1200
OUTPUT_TOKENS = 700
PEAK_BYTES = 9_000_000_000


def local_content(**changes: JsonValue) -> dict[str, JsonValue]:
    """The starting configuration (docs/local_start.json) with ``changes``."""
    content: dict[str, JsonValue] = json.loads(LOCAL_START.read_text(encoding="utf-8"))
    content.update(changes)
    return content


def make_snapshot(hub: Path, content: dict[str, JsonValue]) -> Path:
    """A snapshot folder for ``content`` in the cache folder ``hub``: a ``config.json``
    with the quantization, and an index that names two empty weight files."""
    name = str(content["model_id"]).replace("/", "--")
    folder = hub / f"models--{name}" / "snapshots" / str(content["weights_revision"])
    folder.mkdir(parents=True)
    text = json.dumps({"model_type": "gemma4_unified", "quantization": content["quantization"]})
    (folder / "config.json").write_text(text, encoding="utf-8")
    files = ["model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"]
    for file in files:
        (folder / file).write_bytes(b"")
    index = {"metadata": {}, "weight_map": {"a": files[0], "b": files[1], "c": files[0]}}
    (folder / "model.safetensors.index.json").write_text(json.dumps(index), encoding="utf-8")
    return folder


class Clock:
    """Seconds that pass only when a fake runner says so."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass(frozen=True)
class Answer:
    """One scripted generation; ``error`` is raised instead of an answer."""

    text: str = ""
    stop: StopReason = StopReason.STOP
    seconds: float = 10.0
    error: BaseException | None = None


@dataclass
class FakeRunner:
    """Answers from ``script``, one entry for each call, and records what it was given."""

    script: Sequence[Answer]
    clock: Clock = field(default_factory=Clock)
    load_seconds: float = 30.0
    load_error: BaseException | None = None
    model_id: str = MODEL
    loads: int = 0
    calls: list[list[Turn]] = field(default_factory=list)
    images: list[list[SentImage]] = field(default_factory=list)
    deadlines: list[float] = field(default_factory=list)

    def load(self) -> None:
        self.loads += 1
        self.clock.now += self.load_seconds
        if self.load_error is not None:
            raise self.load_error

    def generate(
        self, turns: Sequence[Turn], images: Sequence[SentImage], deadline: float
    ) -> Generated:
        answer = self.script[len(self.calls)]
        self.calls.append(list(turns))
        self.images.append(list(images))
        self.deadlines.append(deadline)
        self.clock.now += answer.seconds
        if answer.error is not None:
            raise answer.error
        return Generated(
            text=answer.text,
            stop=answer.stop,
            input_tokens=INPUT_TOKENS,
            output_tokens=OUTPUT_TOKENS,
            seconds=answer.seconds,
            peak_memory_bytes=PEAK_BYTES,
            images=tuple(ImageUse((i.width, i.height), (1344, 1872), 1092) for i in images),
        )


def make_local(runner: FakeRunner, limit_seconds: float = LIMIT_SECONDS) -> LocalExtractor:
    return LocalExtractor(
        runner,
        load_prompt("v2"),
        load_local_texts("v1"),
        model_output_schema(),
        limit_seconds,
        runner.clock,
    )


def good(page_count: int = 1, label: str = "loc") -> str:
    return model_text(DocType.DELIVERY_NOTE, page_count, label)


NULLED = ("item_code", "item_name", "spec", "unit", "qty", "unit_price", "amount", "note")
"""Line fields ``broken`` marks as read without a value: eight problems of one kind."""


def broken(label: str = "loc") -> str:
    """Model text of the right shape with nine semantic problems on one page: eight line
    fields read without a value, and a header field with a page that does not exist."""
    data = json.loads(good(1, label))
    for name in NULLED:
        data["lines"][0][name] = {
            "status": "read",
            "value": None,
            "evidence_text": None,
            "page": 1,
        }
    data["header"]["doc_number"]["page"] = 7
    return json.dumps(data, ensure_ascii=False)


BROKEN_PLACES = (*(f"lines[0].{name}" for name in NULLED), "header.doc_number")
