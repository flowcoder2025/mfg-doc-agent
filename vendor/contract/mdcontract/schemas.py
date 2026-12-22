"""JSON Schemas generated from the contract shapes.

    python -m mdcontract.schemas write DIR   # write DIR/<name>.schema.json
    python -m mdcontract.schemas check DIR   # exit 1 if DIR differs from the shapes

The bench repository commits the output under ``contract/schemas/``. The
directory is always passed explicitly; this module reads no path of its own.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from ._types import NON_BLANK_PATTERN, NON_BLANK_TEXT_PATTERN, refuse_surrogates
from .case import Case, CaseInput, Expected, Manifest, SourceRecord
from .extraction import ExtractionResult, ModelExtraction
from .reconcile_result import ReconcileResult
from .run import DocOutput, RawResponses, RunInfo, StepOutput
from .world import WorldFile

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "model_output": ModelExtraction,
    "extraction_result": ExtractionResult,
    "world": WorldFile,
    "case": Case,
    "case_input": CaseInput,
    "source": SourceRecord,
    "expected": Expected,
    "manifest": Manifest,
    "reconcile_result": ReconcileResult,
    "run": RunInfo,
    "step_output": StepOutput,
    "doc_output": DocOutput,
    "raw_response": RawResponses,
}
"""Schema file stem to shape. ``model_output`` is the schema sent to the provider."""

SUFFIX = ".schema.json"

TEXT_END = "$(?![\\s\\S])"
"""What a pattern's final ``$`` becomes in the written schemas. ECMA-262 reads ``$`` as the
end of the text, but Python JSON Schema validators (``jsonschema``) apply a pattern with
``re.search``, where ``$`` also matches before a final newline. ``(?![\\s\\S])`` (nothing
follows) is the true end in both engines. The pydantic shapes keep their plain ``$``
(Rust regex reads it as the end of the text)."""

PROVIDER_SCHEMA = "model_output"
"""Sent to the provider as it is: it has no pattern (T-CON 2) and is never rewritten, so
that it stays byte for byte the shape the real provider calls were checked with."""


def _true_end(pattern: str) -> str:
    if pattern == NON_BLANK_PATTERN:
        pattern = NON_BLANK_TEXT_PATTERN
    pattern = refuse_surrogates(pattern)
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        return pattern[:-1] + TEXT_END
    return pattern


def _rewrite_patterns(node: object) -> object:
    if isinstance(node, dict):
        return {
            key: _true_end(value)
            if key == "pattern" and isinstance(value, str)
            else _rewrite_patterns(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_rewrite_patterns(item) for item in node]
    return node


def build_schema(model: type[BaseModel], *, true_end: bool = True) -> dict[str, object]:
    """The JSON Schema of one shape.

    With ``true_end`` (the written files) the patterns are for engines with lookahead
    (ECMA-262, Python ``re``): every final ``$`` is ``TEXT_END``, the purchase order class
    also refuses lone surrogates (``refuse_surrogates``), and a reason's pattern reads the
    whole text to refuse them anywhere (``NON_BLANK_TEXT_PATTERN``). With ``true_end=False`` the
    patterns are pydantic's own, for Rust ``regex`` or RE2 based validators (no lookahead,
    no surrogates)."""
    schema: dict[str, object] = TypeAdapter(model).json_schema(mode="validation")
    if not true_end:
        return schema
    rewritten = _rewrite_patterns(schema)
    assert isinstance(rewritten, dict)
    return rewritten


def build_schemas() -> dict[str, dict[str, object]]:
    return {
        name: build_schema(model, true_end=name != PROVIDER_SCHEMA)
        for name, model in SCHEMA_MODELS.items()
    }


def render(schema: dict[str, object]) -> str:
    """Canonical file text: sorted keys, two-space indent, trailing newline."""
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_schemas(directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, schema in build_schemas().items():
        path = directory / f"{name}{SUFFIX}"
        path.write_text(render(schema), encoding="utf-8")
        written.append(path)
    return written


def stale_schemas(directory: Path) -> list[str]:
    """Return a message per schema file that is missing, extra or out of date."""
    problems: list[str] = []
    expected = {f"{name}{SUFFIX}": render(schema) for name, schema in build_schemas().items()}
    present = {path.name for path in directory.glob(f"*{SUFFIX}")} if directory.is_dir() else set()
    for file_name, text in sorted(expected.items()):
        path = directory / file_name
        if file_name not in present:
            problems.append(f"missing: {file_name}")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"out of date: {file_name}")
    for extra in sorted(present - set(expected)):
        problems.append(f"not generated by mdcontract: {extra}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in {"write", "check"}:
        print("usage: python -m mdcontract.schemas write|check DIR", file=sys.stderr)
        return 2
    directory = Path(argv[2])
    if argv[1] == "write":
        for path in write_schemas(directory):
            print(f"wrote {path.name}")
        return 0
    problems = stale_schemas(directory)
    for problem in problems:
        print(problem)
    if problems:
        print("run: python -m mdcontract.schemas write DIR", file=sys.stderr)
        return 1
    print(f"{len(SCHEMA_MODELS)} schemas up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
