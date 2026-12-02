"""Reading the files ``mda load-master`` and ``mda run-case`` take, before any database.

* ``read_world_file``: a ``world.yaml`` (``WorldFile``). ``run-case`` always reads the
  application's own copy, ``WORLD_FILE`` (``data/world/world.yaml`` under the repository).
* ``read_case``: a case input folder (``mdcontract.layout``: ``case_input.yaml`` and
  ``docs/<doc_id>/p<n>.png``) and, for ``--oracle``, the oracle folder (``<doc_id>.json``,
  the stored ``ExtractionResult`` shape). Everything is checked here, so a case that
  cannot run is refused before a database is made and before any step runs.
* ``master_data_problems``: the world with the case's initial state added must be master
  data the application loads (``mdcontract.case.initial_state_errors``, the checks of
  ``MasterSnapshot``, and the 4장 invariants of the price lists over the merged tables).

YAML is read with PyYAML's safe loader (plain data only, no tags that build objects) that
also refuses a key repeated in one mapping (a second ``partners:`` or ``steps:`` would
otherwise replace the first without a word), merge keys (``<<``), anchors and aliases.
Values the shapes want as text must be quoted in the file, as the contract's examples do
(an unquoted ``60`` is a number and an unquoted ``2026-11-03`` a date).

No module here touches Django, so the command can refuse an input with its own exit code
before it sets up a database (``docs/RUN_CASE.md``).
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never

import yaml
from mdcontract.case import (
    ApproveStep,
    CaseInput,
    ChooseStep,
    ConfirmQtyStep,
    EditStep,
    HoldStep,
    InitialState,
    ProcessStep,
    initial_state_errors,
)
from mdcontract.enums import DOC_TARGET_CHOICES, OracleMode
from mdcontract.extraction import ExtractionResult, parse_field_path
from mdcontract.layout import (
    case_input_doc_dir,
    case_input_file,
    case_input_layout_errors,
    oracle_docs,
    oracle_file,
    page_files,
    read_oracle,
)
from mdcontract.semantic import semantic_errors
from mdcontract.world import WorldFile
from pydantic import ValidationError

from mda.config import REPO_ROOT
from mda.reconcile_inputs import MasterSnapshot, ReconcileInputError

WORLD_FILE = REPO_ROOT / "data" / "world" / "world.yaml"
"""The master data ``run-case`` loads (plan 5.2: "세계"), a copy kept in sync from the
bench repository (``data/README.md``)."""


class CaseInputError(ValueError):
    """The case input (or its oracle folder) cannot be run. Nothing has run."""


class StepsNotImplemented(ValueError):
    """The case has an approve or hold step: WI-011 adds them. Nothing has run."""


_MERGE_TAG = "tag:yaml.org,2002:merge"


class _UniqueKeyLoader(yaml.SafeLoader):
    """``yaml.SafeLoader`` narrowed to the plain YAML the world and case inputs use: a key
    repeated in one mapping is refused (YAML says keys are unique; PyYAML would keep the
    last), and so are merge keys (``<<``), anchors (``&``) and aliases (``*``), which these
    files never use and which would let a repeated key or a shared value through."""

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            where = None if parent is None else parent.start_mark
            raise yaml.composer.ComposerError(
                "in the collection here", where, "aliases (*) are not accepted", None
            )
        node = super().compose_node(parent, index)
        if self.anchors:  # the node just composed, or one inside it, has an anchor
            anchored = next(iter(self.anchors.values()))
            raise yaml.composer.ComposerError(
                None, None, "anchors (&) are not accepted", anchored.start_mark
            )
        return node

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        seen: set[object] = set()
        for key_node, _value_node in node.value:
            if key_node.tag == _MERGE_TAG:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "merge keys (<<) are not accepted",
                    key_node.start_mark,
                )
            key: object = self.construct_object(key_node, deep=deep)
            try:
                repeated = key in seen
            except TypeError:  # an unhashable key: the base class reports it
                continue
            if repeated:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found a duplicate key {key!r}",
                    key_node.start_mark,
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def read_yaml(path: Path) -> object:
    """The data of a YAML file, read with the safe loader that refuses duplicate keys.
    Raises ``OSError`` or ``ValueError``."""
    text = path.read_text(encoding="utf-8")
    try:
        # A subclass of yaml.SafeLoader: plain data only.
        data: object = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as error:
        raise ValueError(f"{path.name} is not YAML: {error}") from error
    return data


def read_world_file(path: Path) -> WorldFile:
    """A ``world.yaml``. Raises ``OSError`` or ``ValueError`` (pydantic's
    ``ValidationError`` is one: K29 uniqueness and the field shapes)."""
    return WorldFile.model_validate(read_yaml(path))


def price_list_problems(world: WorldFile) -> list[str]:
    """The 4장 invariants ("세계가 지키는 불변식") of the price lists, over every row: the
    unit of a row is its item's base unit or has a conversion, and the periods of one
    partner and item do not overlap (both ends included)."""
    problems: list[str] = []
    base_units = {item.code: item.base_unit for item in world.items}
    converted = {(c.item, c.unit) for c in world.pack_conversions}
    for number, row in enumerate(world.price_lists, start=1):
        where = f"price list row {number} ({row.partner} {row.item})"
        if row.item not in base_units:
            problems.append(f"{where}: item {row.item} is not in the master data")
        elif row.unit != base_units[row.item] and (row.item, row.unit) not in converted:
            problems.append(f"{where}: unit {row.unit} is neither the base unit nor converted")
        for other in world.price_lists[: number - 1]:
            if (other.partner, other.item) == (row.partner, row.item) and (
                row.valid_from <= other.valid_to and other.valid_from <= row.valid_to
            ):
                problems.append(
                    f"{where}: period {row.valid_from}..{row.valid_to} overlaps "
                    f"{other.valid_from}..{other.valid_to}"
                )
    return problems


def master_data_problems(world: WorldFile, initial: InitialState | None) -> list[str]:
    """Why the world with this initial state cannot be loaded, or nothing.

    ``initial_state_errors`` (the contract: K30, units with a conversion, price list
    periods against the world's, partners and items that exist, the partners' roles), then
    what ``MasterSnapshot`` needs to compute with (conversion factors above 0, the base
    unit's factor 1, aliases and purchase order lines that name items), then the price
    list invariants over the merged tables (``price_list_problems``: the world's own rows
    included, which ``initial_state_errors`` does not compare among themselves)."""
    problems = [] if initial is None else initial_state_errors(world, initial)
    if problems:
        return problems
    try:
        merged = MasterSnapshot.from_world(world, initial)
    except (ReconcileInputError, ValidationError) as error:
        return [str(error)]
    return price_list_problems(merged.world)


@dataclass(frozen=True)
class OracleDoc:
    """A given extraction result and the bytes of its file (stored as the raw response)."""

    result: ExtractionResult
    raw: bytes


@dataclass(frozen=True)
class CaseFiles:
    """A checked case input: the case, each document's page bytes in page order, the
    oracle mode, and the given extraction result of every document read from the oracle
    folder (``oracle_for``)."""

    case: CaseInput
    pages: dict[str, list[bytes]]
    mode: OracleMode
    oracle: dict[str, OracleDoc]

    def process_docs(self) -> list[str]:
        """The documents of the process steps, in step order."""
        return [step.doc for step in self.case.steps if isinstance(step, ProcessStep)]

    def oracle_for(self, doc: str) -> OracleDoc | None:
        """The given result this document is processed with, or None (the configured
        extractor reads it)."""
        return self.oracle.get(doc)


def oracle_mode(oracle: bool, before_last: bool) -> OracleMode:
    """``--oracle`` and ``--oracle-before-last`` as the contract's ``OracleMode``."""
    if not oracle:
        return OracleMode.NONE
    return OracleMode.BEFORE_LAST if before_last else OracleMode.ALL


def _step_order_problems(case: CaseInput) -> list[str]:
    """Each document is processed once, and before any other step names it."""
    problems: list[str] = []
    processed: set[str] = set()
    for number, step in enumerate(case.steps, start=1):
        match step:
            case ProcessStep():
                if step.doc in processed:
                    problems.append(f"step {number}: document {step.doc} is processed again")
                processed.add(step.doc)
            case ChooseStep() | EditStep() | ConfirmQtyStep() | ApproveStep() | HoldStep():
                if step.doc not in processed:
                    problems.append(
                        f"step {number}: document {step.doc} is not processed by an earlier step"
                    )
            case _:
                assert_never(step)
    return problems


def _oracle_needed(case: CaseInput, mode: OracleMode) -> list[str]:
    """The documents read from the oracle folder: every processed document for ``all``,
    all but the last process step's for ``before_last``, none for ``none``."""
    processed = [step.doc for step in case.steps if isinstance(step, ProcessStep)]
    match mode:
        case OracleMode.NONE:
            return []
        case OracleMode.ALL:
            return processed
        case OracleMode.BEFORE_LAST:
            return processed[:-1]
        case _:
            assert_never(mode)


def _step_line(step: ChooseStep | EditStep | ConfirmQtyStep) -> str | None:
    """The line a write step names, or None for a step on the document."""
    match step:
        case ChooseStep():
            return None if step.kind in DOC_TARGET_CHOICES else step.target
        case EditStep():
            return parse_field_path(step.path).line_id
        case ConfirmQtyStep():
            return step.line_id
        case _:
            assert_never(step)


def _given_problems(
    case: CaseInput, pages: dict[str, list[bytes]], oracle: dict[str, OracleDoc]
) -> list[str]:
    """A given result must be one the read would keep and one the case's steps fit: the
    semantic checks with the document's page count (as the worker applies them), and every
    line a step names for that document is a line of the result. A document the configured
    extractor reads is not checked here: its lines are the model's."""
    problems: list[str] = []
    for doc, given in oracle.items():
        problems.extend(
            f"oracle file {doc}.json: {error}"
            for error in semantic_errors(given.result, len(pages[doc]))
        )
    for number, step in enumerate(case.steps, start=1):
        if isinstance(step, ProcessStep | ApproveStep | HoldStep) or step.doc not in oracle:
            continue
        line_id = _step_line(step)
        lines = {line.line_id for line in oracle[step.doc].result.lines}
        if line_id is not None and line_id not in lines:
            problems.append(
                f"step {number} ({step.op.value} {step.doc}): the given result has no line "
                f"{line_id}"
            )
    return problems


def read_case(folder: Path, oracle_dir: Path | None, mode: OracleMode) -> CaseFiles:
    """Read and check a case input folder, and the oracle folder when ``mode`` uses it.

    Raises ``StepsNotImplemented`` for a case with an approve or hold step (checked right
    after the case input reads) and ``CaseInputError`` for anything else that keeps the
    case from running: ``case_input.yaml`` missing or not of the ``CaseInput`` shape, a
    folder that does not hold exactly the steps' documents with their pages
    (``case_input_layout_errors``), a document processed twice or named before it is
    processed, an oracle folder with an entry that is not ``<doc_id>.json`` or without a
    document the mode needs, an oracle file that is not an ``ExtractionResult``, or a given
    result that fails the semantic checks for the document's pages or lacks a line a step
    names (``_given_problems``). Oracle files of documents the run does not read from it
    are not opened.
    """
    if (oracle_dir is None) != (mode is OracleMode.NONE):
        raise CaseInputError("an oracle folder goes with --oracle and only with it")
    try:
        case = CaseInput.model_validate(read_yaml(case_input_file(folder)))
    except (OSError, ValueError) as error:
        raise CaseInputError(f"case_input.yaml: {error}") from error
    held = [
        f"step {number} ({step.op.value})"
        for number, step in enumerate(case.steps, start=1)
        if isinstance(step, ApproveStep | HoldStep)
    ]
    if held:
        raise StepsNotImplemented(
            "approve and hold steps are not implemented yet (WI-011): " + ", ".join(held)
        )
    problems = case_input_layout_errors(folder, [step.doc for step in case.steps])
    problems += _step_order_problems(case)
    if problems:
        raise CaseInputError("; ".join(problems))
    try:
        pages = {
            doc: [page.read_bytes() for page in page_files(case_input_doc_dir(folder, doc))]
            for doc in sorted({step.doc for step in case.steps})
        }
    except (OSError, ValueError) as error:
        raise CaseInputError(f"page images: {error}") from error
    oracle: dict[str, OracleDoc] = {}
    needed = _oracle_needed(case, mode)
    if oracle_dir is not None:
        try:
            present = set(oracle_docs(oracle_dir))
        except (OSError, ValueError) as error:
            raise CaseInputError(f"oracle folder: {error}") from error
        missing = sorted(set(needed) - present)
        if missing:
            raise CaseInputError(f"oracle folder: no result for {missing}")
        for doc in needed:
            try:
                raw = oracle_file(oracle_dir, doc).read_bytes()
                result = read_oracle(oracle_dir, doc)  # the contract's reader
            except (OSError, ValueError) as error:
                raise CaseInputError(f"oracle file {doc}.json: {error}") from error
            oracle[doc] = OracleDoc(result=result, raw=raw)
    problems = _given_problems(case, pages, oracle)
    if problems:
        raise CaseInputError("; ".join(problems))
    return CaseFiles(case=case, pages=pages, mode=mode, oracle=oracle)
