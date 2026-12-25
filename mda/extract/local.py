"""The local extractor: page images to a model on this machine, model text back
(docs/local.md).

What does not depend on the runner lives here; ``mda.extract.runner_mlx`` loads the
weights and generates. The runner is given to the constructor (``ModelRunner``).

* One time limit for a document (``LIMIT_SECONDS``, 900 s, wall clock), started when
  ``extract`` is called: scaling the pages, loading the model when this is the first
  document, and every attempt count against it. The runner gets the instant the limit
  ends and stops between tokens; an answer that is complete but ended after the limit
  is a ``timeout`` too.
* Up to ``MAX_ATTEMPTS`` (3) attempts. Only an answer the shared checks
  (``mda.extract.finish``) refuse is asked for again; a truncated answer, a timeout
  or an exception of the runner ends the read. Generation is deterministic, so the
  three inputs differ:

  1. one user turn: the prompt, the fixed sentence of a kind a person chose (when there
     is one), and the form of the answer with the schema;
  2. the first turn, the refused answer, and a turn with every problem found;
  3. the first turn followed by the problems of the earlier answers, without the
     answers themselves.

* The problem list (``answer_problems``) is made for the model: every problem, grouped
  by kind, with places in the model's own JSON. Whether an answer passes is decided by
  ``mda.extract.finish`` alone.
* The raw response is every attempt in order (``mda.extract.attempts``) with all the
  runner returned, but no prompt text. Usage is the sum over the attempts.
* No name or path reaches this module. An exception of the runner is reported by its
  type; its text, which can hold a path of this machine, goes to standard error only.
"""

import json
import re
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol, assert_never

from mdcontract.enums import DocType, FailureKind, SemanticCode
from mdcontract.extraction import ExtractionResult, ModelExtraction, to_stored
from mdcontract.semantic import semantic_errors
from pydantic import JsonValue, ValidationError

from mda.extract import ExtractOptions, ExtractOutcome, Failure, ProviderMeta, Success
from mda.extract.attempts import Attempt, encode_attempts
from mda.extract.external import HINT_SEPARATOR, PROMPT_VERSION_RE, PROMPTS_DIR, hint_sentence
from mda.extract.finish import outcome_from_model_output
from mda.extract.images import PageImageError, SentImage, fit_page

PROVIDER_HOST = "local"
LIMIT_SECONDS = 900.0
MAX_ATTEMPTS = 3
PROBLEM_TEXT_LIMIT = 6000
PROBLEM_KIND_LIMIT = 300
SCHEMA_MARK = "{{SCHEMA}}"
PROBLEMS_MARK = "{{PROBLEMS}}"


# --- the runner ------------------------------------------------------------------------


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class StopReason(StrEnum):
    """Why a generation ended."""

    STOP = "stop"
    LENGTH = "length"
    DEADLINE = "deadline"


@dataclass(frozen=True, slots=True)
class Turn:
    role: Role
    text: str


@dataclass(frozen=True, slots=True)
class ImageUse:
    """One page image as the runner used it: its size, the size that went into the
    model (width, height in pixels) and its number of image tokens."""

    received: tuple[int, int]
    used: tuple[int, int]
    tokens: int


@dataclass(frozen=True, slots=True)
class Generated:
    """What one generation gave."""

    text: str
    stop: StopReason
    input_tokens: int
    output_tokens: int
    seconds: float
    peak_memory_bytes: int
    images: tuple[ImageUse, ...]


class ModelRunner(Protocol):
    """Runs one model on this machine (``mda.extract.runner_mlx``)."""

    model_id: str

    def load(self) -> None:
        """Load the model. Called once, before the first ``generate``."""

    def generate(
        self, turns: Sequence[Turn], images: Sequence[SentImage], deadline: float
    ) -> Generated:
        """Generate an answer to ``turns``; ``images`` belong to the first user turn.
        Generation stops at the first token after ``deadline``, an instant of the
        extractor's clock (``time.monotonic``)."""


# --- the texts -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LocalTexts:
    """The local extractor's own texts: ``mda/extract/prompts/local_<version>_*.md``."""

    shape: str
    second: str
    third: str


def _local_text(version: str, part: str, mark: str) -> str:
    name = f"local_{version}_{part}.md"
    try:
        text = (PROMPTS_DIR / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"{name} cannot be read: {type(error).__name__}") from error
    if text.count(mark) != 1:
        raise ValueError(f"{name} must hold {mark} exactly once")
    return text


def load_local_texts(version: str) -> LocalTexts:
    """The three texts of ``version`` (``v1``, ``v2`` ...). Raises ``ValueError``."""
    if PROMPT_VERSION_RE.fullmatch(version) is None:
        raise ValueError(f"local prompt version {version!r} is not v1, v2, ...")
    return LocalTexts(
        shape=_local_text(version, "shape", SCHEMA_MARK),
        second=_local_text(version, "second", PROBLEMS_MARK),
        third=_local_text(version, "third", PROBLEMS_MARK),
    )


def _ordered(value: object) -> object:
    if isinstance(value, list):
        return [_ordered(item) for item in value]
    if not isinstance(value, dict):
        return value
    out = {key: _ordered(item) for key, item in value.items()}
    properties, required = out.get("properties"), out.get("required")
    if (
        isinstance(properties, dict)
        and isinstance(required, list)
        and all(isinstance(name, str) for name in required)
        and set(required) == set(properties)
    ):
        out["properties"] = {name: properties[name] for name in required}
    return out


def ordered_schema(schema: Mapping[str, object]) -> dict[str, object]:
    """``schema`` with the ``properties`` of every object in the order of its
    ``required`` list (wherever both name the same keys). Equal to ``schema`` as a
    value. The contract's file lists them alphabetically, and a grammar made from a
    schema makes the model write the keys in the order of ``properties``: ``status``
    must come before the value it decides."""
    ordered = _ordered(dict(schema))
    if not isinstance(ordered, dict):  # pragma: no cover - a dict stays a dict
        raise TypeError("a schema is a JSON object")
    return ordered


# --- what is wrong with an answer, for the model ---------------------------------------


@dataclass(frozen=True, slots=True)
class Problem:
    """One problem: its kind in words, and the place in the answer's JSON (empty for
    the answer as a whole)."""

    kind: str
    place: str


def json_place(parts: Iterable[int | str]) -> str:
    """``("lines", 3, "qty")`` as ``lines[3].qty``."""
    place = ""
    for part in parts:
        if isinstance(part, int):
            place += f"[{part}]"
        else:
            place += f".{part}" if place else part
    return place


def _semantic_kind(code: SemanticCode, page_count: int) -> str:
    match code:
        case SemanticCode.READ_WITHOUT_VALUE:
            return (
                "status is read but value is null or blank (read needs the printed value;"
                " an empty or missing box is absent, a covered one is unreadable)"
            )
        case SemanticCode.VALUE_WITHOUT_READ:
            return "status is not read but value is not null (only read has a value)"
        case SemanticCode.PAGE_OUT_OF_RANGE:
            return f"page is outside 1..{page_count} (the number of page images)"
        case SemanticCode.OTHER_WITH_CONTENT:
            return (
                "doc_type is other but there are lines or a header field with status read"
                " (other has neither)"
            )
        case _:
            assert_never(code)


def _semantic_place(path: str, index_of: Mapping[str, int]) -> str:
    """A path of ``mdcontract.semantic`` (``line:p1-3.qty``) in the model's own JSON,
    which holds no line ids (``lines[2].qty``)."""
    if not path.startswith("line:"):
        return path
    ident, dot, name = path.removeprefix("line:").partition(".")
    return f"lines[{index_of[ident]}].{name if dot else 'page'}"


def _found(text: str, page_count: int) -> list[Problem]:
    try:
        model = ModelExtraction.model_validate(json.loads(text))
    except ValidationError as error:
        return [Problem(item["msg"], json_place(item["loc"])) for item in error.errors()]
    except (ValueError, RecursionError) as error:
        return [Problem(f"the answer is not JSON ({type(error).__name__}: {error})", "")]
    # A line page below 1 forms no line id, so ``to_stored`` refuses the whole answer. It is
    # listed here and set to 1, for the other problems of the answer to be found as well.
    low = {n for n, line in enumerate(model.lines) if line.page < 1}
    lines = [
        line.model_copy(update={"page": 1}) if n in low else line
        for n, line in enumerate(model.lines)
    ]
    result: ExtractionResult = to_stored(model.model_copy(update={"lines": lines}))
    index_of = {line.line_id: n for n, line in enumerate(result.lines)}
    low_kind = _semantic_kind(SemanticCode.PAGE_OUT_OF_RANGE, page_count)
    return [Problem(low_kind, f"lines[{n}].page") for n in sorted(low)] + [
        Problem(_semantic_kind(e.code, page_count), _semantic_place(e.path, index_of))
        for e in semantic_errors(result, page_count)
    ]


def answer_problems(text: str, page_count: int, detail: str) -> list[Problem]:
    """Every problem of an answer that ``mda.extract.finish`` refused with ``detail``.
    When this function finds none itself, ``detail`` is the one problem."""
    try:
        found = _found(text, page_count)
    except Exception:
        found = []
    return found or [Problem(detail, "")]


def problem_text(problems: Sequence[Problem], limit: int = PROBLEM_TEXT_LIMIT) -> str:
    """The problems as a list with one entry per kind and every place it occurs in, in
    at most ``limit`` characters; what does not fit is counted at the end."""
    places: dict[str, list[str]] = {}
    for problem in dict.fromkeys(problems):
        places.setdefault(problem.kind, []).append(problem.place)
    room = limit - len("\n- and 1000000 more")
    out = ""
    left_out = 0
    for kind, where in places.items():
        shown = re.sub(r"\s+", " ", kind)
        if len(shown) > PROBLEM_KIND_LIMIT:
            shown = shown[:PROBLEM_KIND_LIMIT] + "..."
        head = ("\n" if out else "") + f"- {shown}"
        written = False
        for place in where:
            added = "" if written else head
            if place:
                added += f"{',' if written else ':'} {place}"
            if len(out) + len(added) > room:
                left_out += 1
                continue
            out += added
            written = True
    if left_out:
        out += ("\n" if out else "") + f"- and {left_out} more"
    return out


# --- the extractor ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Refused:
    """An answer the shared checks refused."""

    text: str
    detail: str
    problems: tuple[Problem, ...]


def _body(made: Generated) -> dict[str, JsonValue]:
    return {
        "text": made.text,
        "finish_reason": made.stop.value,
        "input_tokens": made.input_tokens,
        "output_tokens": made.output_tokens,
        "seconds": made.seconds,
        "peak_memory_bytes": made.peak_memory_bytes,
        "images": [
            {"received": list(i.received), "used": list(i.used), "tokens": i.tokens}
            for i in made.images
        ],
    }


def _to_stderr(error: Exception) -> None:
    """The whole error for the person at the terminal. It is not put in the outcome:
    a library's message can name a folder of this machine, and outcomes are published."""
    print("mda: the local model runner failed:", file=sys.stderr)
    traceback.print_exception(error, file=sys.stderr)


class LocalExtractor:
    """Reads one document with a model on this machine. The runner, the prompt, the
    local texts, the output schema and the limit are given to the constructor."""

    def __init__(
        self,
        runner: ModelRunner,
        prompt: str,
        texts: LocalTexts,
        schema: Mapping[str, object],
        limit_seconds: float = LIMIT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit_seconds <= 0:
            raise ValueError("the time limit must be positive")
        self._runner = runner
        self._prompt = prompt
        self._texts = texts
        self._shape = texts.shape.replace(
            SCHEMA_MARK, json.dumps(ordered_schema(schema), ensure_ascii=False)
        )
        self._limit = limit_seconds
        self._clock = clock
        self._loaded = False

    def first_text(self, hint: DocType | None) -> str:
        """The text of the first user turn."""
        parts = [self._prompt.rstrip("\n")]
        if hint is not None:
            parts.append(hint_sentence(hint))
        parts.append(self._shape)
        return HINT_SEPARATOR.join(parts)

    def _turns(self, hint: DocType | None, refused: Sequence[_Refused]) -> list[Turn]:
        first = self.first_text(hint)
        if not refused:
            return [Turn(Role.USER, first)]
        if len(refused) == 1:
            listed = problem_text(refused[0].problems)
            return [
                Turn(Role.USER, first),
                Turn(Role.ASSISTANT, refused[0].text),
                Turn(Role.USER, self._texts.second.replace(PROBLEMS_MARK, listed)),
            ]
        listed = problem_text([p for answer in refused for p in answer.problems])
        third = self._texts.third.replace(PROBLEMS_MARK, listed)
        return [Turn(Role.USER, first.rstrip("\n") + HINT_SEPARATOR + third)]

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        start = self._clock()
        deadline = start + self._limit
        meta = ProviderMeta(PROVIDER_HOST, self._runner.model_id, None)
        try:
            images = [fit_page(page, opts.max_long_edge) for page in pages]
        except PageImageError as error:
            detail = f"page image not sent: {error}"
            return Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
        # Only on the document that loads the model; goes into its first attempt.
        loading: dict[str, JsonValue] = {}
        if not self._loaded:
            before = self._clock()
            try:
                self._runner.load()
            except Exception as error:
                _to_stderr(error)
                detail = f"provider_error: loading the model raised {type(error).__name__}"
                return Failure(FailureKind.PROVIDER_ERROR, detail, None, None, meta)
            self._loaded = True
            loading = {"load_seconds": round(self._clock() - before, 3)}

        attempts: list[Attempt] = []
        refused: list[_Refused] = []
        usage: dict[str, int] | None = None

        def failed(kind: FailureKind, why: str) -> Failure:
            count = f" ({len(attempts)} attempts)" if len(attempts) > 1 else ""
            return _with_raw(Failure(kind, why + count, None, usage, meta), attempts)

        while len(attempts) < MAX_ATTEMPTS:
            if self._clock() >= deadline:
                return failed(
                    FailureKind.TIMEOUT,
                    f"timeout: no time left for attempt {len(attempts) + 1} within"
                    f" {self._limit:g} s, model loading included",
                )
            turns = self._turns(opts.doc_type_hint, refused)
            extra = loading if not attempts else {}
            try:
                made = self._runner.generate(turns, images, deadline)
            except Exception as error:
                _to_stderr(error)
                name = type(error).__name__
                attempts.append(Attempt("provider_error", {"error": name, **extra}))
                return failed(
                    FailureKind.PROVIDER_ERROR, f"provider_error: the runner raised {name}"
                )
            body: dict[str, JsonValue] = {**_body(made), **extra}
            before_this = usage or {"input_tokens": 0, "output_tokens": 0}
            usage = {
                "input_tokens": before_this["input_tokens"] + made.input_tokens,
                "output_tokens": before_this["output_tokens"] + made.output_tokens,
            }
            if made.stop is StopReason.DEADLINE or self._clock() > deadline:
                attempts.append(Attempt("timeout", body))
                return failed(
                    FailureKind.TIMEOUT,
                    f"timeout: no complete answer within {self._limit:g} s, model loading included",
                )
            if made.stop is StopReason.LENGTH:
                attempts.append(Attempt("truncated", body))
                return failed(
                    FailureKind.TRUNCATED,
                    f"truncated: the answer reached the output limit ({made.output_tokens} tokens)",
                )
            checked = outcome_from_model_output(made.text, len(pages), b"", None, None)
            if isinstance(checked, Success):
                attempts.append(Attempt("success", body))
                return _with_raw(replace(checked, usage=usage, provider_meta=meta), attempts)
            attempts.append(Attempt("malformed", body))
            problems = answer_problems(made.text, len(pages), checked.detail)
            refused.append(_Refused(made.text, checked.detail, tuple(problems)))
        return failed(FailureKind.MALFORMED, refused[-1].detail)


def _with_raw[T: (Success, Failure)](outcome: T, attempts: Sequence[Attempt]) -> T | Failure:
    """``outcome`` with the attempts as its raw response (none when there was none)."""
    if not attempts:
        return outcome
    try:
        return replace(outcome, raw_response=encode_attempts(attempts))
    except ValueError as error:
        detail = f"provider_error: the runner's answer could not be kept: {error}"
        return Failure(
            FailureKind.PROVIDER_ERROR, detail, None, outcome.usage, outcome.provider_meta
        )
