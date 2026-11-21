"""File layout of the inputs of the two application commands (RULES.md 5.2).

The bench measurement command writes these folders and calls the app::

    mda extract-batch <batch folder> --config <config file> --out <run folder>
    mda run-case <case input folder> --level clean|scan --config <config file>
                 --out <run folder> [--oracle <oracle folder>] [--oracle-before-last]

Case input folder (``run-case``)::

    case_input.yaml               CaseInput
    docs/<doc_id>/p<n>.png        page images of one degradation level only

The measurement command picks the level when it builds the folder; ``--level`` is the
label the app writes into ``run.json``.

Batch folder (``extract-batch``)::

    <doc_id>/p<n>.png

Oracle folder (``--oracle``)::

    <doc_id>.json                 ExtractionResult (stored shape)

Config file (``--config``): one JSON object. Its content is what ``RunInfo.config``
records; the app computes ``config_id`` from it.

Pages are named ``p<n>.png`` with ``n`` from 1 and no leading zero; page order is
numeric order and the numbers run 1..N without gaps. The output folder layout is in
``run.py``; ``load_run_dir`` reads an output folder.

This module and ``schemas.py`` are the only ones that touch files. ``import mdcontract``
does not import them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from ._types import ID_PATTERN
from .extraction import ExtractionResult
from .run import (
    DOC_FILE_RE,
    RUN_FILE,
    STEP_FILE_RE,
    DocOutput,
    RunInfo,
    RunOutput,
    StepOutput,
)

CASE_INPUT_FILE = "case_input.yaml"
CASE_INPUT_DOCS_DIR = "docs"
PAGE_RE = re.compile(r"^p([1-9][0-9]*)\.png$")
ORACLE_RE = re.compile(r"^(" + ID_PATTERN[1:-1] + r")\.json$")
_ID_RE = re.compile(ID_PATTERN)

_CONFIG_ADAPTER: TypeAdapter[dict[str, JsonValue]] = TypeAdapter(dict[str, JsonValue])


def page_file_name(page: int) -> str:
    if page < 1:
        raise ValueError("pages are numbered from 1")
    return f"p{page}.png"


def case_input_file(folder: Path) -> Path:
    return folder / CASE_INPUT_FILE


def case_input_doc_dir(folder: Path, doc: str) -> Path:
    return folder / CASE_INPUT_DOCS_DIR / doc


def case_input_page(folder: Path, doc: str, page: int) -> Path:
    return case_input_doc_dir(folder, doc) / page_file_name(page)


def batch_doc_dir(folder: Path, doc: str) -> Path:
    return folder / doc


def batch_page(folder: Path, doc: str, page: int) -> Path:
    return batch_doc_dir(folder, doc) / page_file_name(page)


def oracle_file(folder: Path, doc: str) -> Path:
    return folder / f"{doc}.json"


def _visible(entries: list[Path]) -> list[Path]:
    return [e for e in entries if not e.name.startswith(".")]


def page_files(doc_dir: Path) -> list[Path]:
    """The page images of one document in page order.

    Raises ``ValueError`` on any other file, on a gap in the numbering, or when there is
    no page.
    """
    numbered: dict[int, Path] = {}
    for entry in _visible(list(doc_dir.iterdir())):
        match = PAGE_RE.match(entry.name)
        if match is None or not entry.is_file():
            raise ValueError(f"unexpected entry in {doc_dir.name}: {entry.name}")
        numbered[int(match.group(1))] = entry
    if not numbered:
        raise ValueError(f"no page image in {doc_dir.name}")
    if sorted(numbered) != list(range(1, len(numbered) + 1)):
        raise ValueError(f"page numbers in {doc_dir.name} are not 1..{len(numbered)}")
    return [numbered[n] for n in sorted(numbered)]


def _doc_dirs(folder: Path) -> list[str]:
    docs: list[str] = []
    for entry in sorted(_visible(list(folder.iterdir()))):
        if not entry.is_dir() or _ID_RE.match(entry.name) is None:
            raise ValueError(f"unexpected entry: {entry.name}")
        docs.append(entry.name)
    return docs


def batch_docs(folder: Path) -> list[str]:
    """Document ids of a batch folder (one subfolder per document)."""
    return _doc_dirs(folder)


def case_input_docs(folder: Path) -> list[str]:
    """Document ids under ``docs/`` of a case input folder."""
    return _doc_dirs(folder / CASE_INPUT_DOCS_DIR)


def case_input_layout_errors(folder: Path, step_docs: list[str]) -> list[str]:
    """A case input folder holds exactly the documents its steps name, each with pages."""
    problems: list[str] = []
    if not case_input_file(folder).is_file():
        problems.append(f"{CASE_INPUT_FILE} missing")
    extra = sorted(
        set(_visible(list(folder.iterdir())))
        - {
            case_input_file(folder),
            folder / CASE_INPUT_DOCS_DIR,
        }
    )
    problems.extend(f"unexpected entry: {p.name}" for p in extra)
    try:
        docs = case_input_docs(folder)
    except (ValueError, FileNotFoundError) as error:
        return [*problems, str(error)]
    if set(docs) != set(step_docs):
        problems.append(f"documents {sorted(docs)} differ from the steps' {sorted(set(step_docs))}")
    for doc in docs:
        try:
            page_files(case_input_doc_dir(folder, doc))
        except ValueError as error:
            problems.append(str(error))
    return problems


def oracle_docs(folder: Path) -> list[str]:
    """Document ids of an oracle folder."""
    docs: list[str] = []
    for entry in sorted(_visible(list(folder.iterdir()))):
        match = ORACLE_RE.match(entry.name)
        if match is None or not entry.is_file():
            raise ValueError(f"unexpected entry in oracle folder: {entry.name}")
        docs.append(match.group(1))
    return docs


def read_oracle(folder: Path, doc: str) -> ExtractionResult:
    text = oracle_file(folder, doc).read_text(encoding="utf-8")
    return ExtractionResult.model_validate(json.loads(text))


def read_config(path: Path) -> dict[str, JsonValue]:
    """The ``--config`` file: one JSON object, recorded as ``RunInfo.config``."""
    return _CONFIG_ADAPTER.validate_python(json.loads(path.read_text(encoding="utf-8")))


def load_run_dir(path: Path) -> RunOutput:
    """Read a run folder. Unknown file names are an error."""
    run: RunInfo | None = None
    steps: list[StepOutput] = []
    docs: list[DocOutput] = []
    for entry in sorted(path.iterdir()):
        if entry.name.startswith("."):
            continue
        text = entry.read_text(encoding="utf-8")
        if entry.name == RUN_FILE:
            run = RunInfo.model_validate(json.loads(text))
        elif (step_match := STEP_FILE_RE.match(entry.name)) is not None:
            step = StepOutput.model_validate(json.loads(text))
            if step.step != int(step_match.group(1)):
                raise ValueError(f"{entry.name} holds step {step.step}")
            steps.append(step)
        elif (doc_match := DOC_FILE_RE.match(entry.name)) is not None:
            doc = DocOutput.model_validate(json.loads(text))
            if doc.doc != doc_match.group(1):
                raise ValueError(f"{entry.name} holds doc {doc.doc}")
            docs.append(doc)
        else:
            raise ValueError(f"unexpected file in run folder: {entry.name}")
    if run is None:
        raise ValueError(f"{RUN_FILE} missing")
    steps.sort(key=lambda s: s.step)
    return RunOutput(run=run, steps=steps, docs=docs)
