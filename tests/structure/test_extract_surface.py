"""What the extractor surface check decides (R and E1 to E5 in
tools/repo_rules/extract_surface.py), with the corpus side by side: code
written the way the plan and the reviews describe must pass (PASS_*), and the
placement, signature, options, identity-word and import violations must fail
(FAIL_*).

What the check does not decide (renamed identifiers, helper objects, injected
Protocols, dynamic access) is left to T-JOB 6 and the WI-007 review."""

import dataclasses
import importlib
import subprocess
import sys
import textwrap
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tools.repo_rules import extract_surface as es
from tools.repo_rules.common import REPO_ROOT, repo_files

# --- the real repository ---------------------------------------------------------


def test_repository_extract_surface() -> None:
    assert es.all_checks(REPO_ROOT) == []


# --- helpers ---------------------------------------------------------------------


@pytest.fixture
def plant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for key in [k for k in sys.modules if k.startswith("planted_")]:
        del sys.modules[key]


def install(root: Path, modules: dict[str, str], *, extract_init: bool = True) -> str:
    """A package ``planted_<id>`` with an ``extract`` subpackage; module keys are
    paths under it, and ``PKG`` in the texts is replaced by its name. Without
    ``extract_init`` the ``extract`` folder gets no ``__init__.py`` unless the
    modules hold one."""
    name = f"planted_{uuid.uuid4().hex[:8]}"
    (root / name / "extract").mkdir(parents=True)
    (root / name / "__init__.py").write_text("", encoding="utf-8")
    for rel, text in modules.items():
        target = root / name / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(text).replace("PKG", name), encoding="utf-8")
    if extract_init and not (root / name / "extract" / "__init__.py").exists():
        (root / name / "extract" / "__init__.py").write_text("", encoding="utf-8")
    return name


def run_all(root: Path, name: str) -> list[str]:
    """Both layers on the planted package, plus the repository-wide parts."""
    package = f"{name}.extract"
    found = [
        *es.check_repo_ast(root, package_dir=f"{name}/extract"),
        *es.check_closure(
            root,
            package_dir=f"{name}/extract",
            search_roots=[root, REPO_ROOT / "vendor" / "contract"],
        ),
        *es.check_private_use(root, package=package),
        *es.check_package_runtime(root, package),
    ]
    return [str(v) for v in found]


# --- PASS: code written the way the plan and the reviews describe -------------------

PASS_RC = """
from dataclasses import dataclass
from typing import Protocol

from mdcontract import DocType, ExtractionResult, FailureKind


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    doc_type_hint: DocType | None
    max_long_edge: int


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Success:
    result: ExtractionResult
    raw_response: bytes
    usage: Usage


@dataclass(frozen=True)
class Failure:
    kind: FailureKind
    detail: str


ExtractOutcome = Success | Failure


@dataclass(frozen=True)
class ExtractorConfig:
    kind: str
    model_id: str
    prompt_version: str
    max_long_edge: int


class Extractor(Protocol):
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome: ...


class Runner(Protocol):  # plan 5.11: the injected runner
    def generate(self, prompt: str, images: list[bytes], max_tokens: int) -> str: ...


class Transport(Protocol):  # an HTTP client that tests replace
    def post(self, url: str, headers: dict[str, str], body: bytes, timeout_s: float) -> bytes: ...


class FakeExtractor:  # plan WI-007: the fake extractor
    def __init__(self, outcome: ExtractOutcome) -> None: ...
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome: ...


class ExternalExtractor:
    def __init__(
        self, transport: Transport, config: ExtractorConfig, timeout_s: float = 180.0
    ) -> None: ...
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome: ...


def config_id(config: ExtractorConfig) -> str: ...  # plan 5.1: the configuration ID


def build_request(
    pages: list[bytes], opts: ExtractOptions, prompt: str, model_id: str
) -> dict[str, object]: ...  # provider layer


def with_raw(failure: Failure, raw_response: bytes) -> Failure: ...
"""

PASS_NORMAL = """
import hashlib
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Protocol

from mdcontract import FailureKind

from PKG.extract.rc import ExtractOptions, Failure

__all__ = ["HttpReply", "LocalExtractor", "RecordingExtractor", "Usage", "load_response"]

STOP_REASONS = {"refusal": FailureKind.REFUSAL, "max_tokens": FailureKind.TRUNCATED}
RETRY_ON = {FailureKind.TIMEOUT}
RENDER_LOCK = threading.Lock()


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    usd: Fraction


@dataclass(frozen=True)
class HttpReply:
    status_code: int
    body: bytes


class JsonTransport(Protocol):
    def post(
        self, url: str, headers: dict[str, str], body: dict[str, object], timeout_s: float
    ) -> HttpReply: ...


def parse_usage(response: dict[str, int]) -> Usage:
    i, o = response["input_tokens"], response["output_tokens"]
    return Usage(i, o, Fraction(4 * i + 20 * o, 1_000_000))


def load_response(responses_dir: Path, sha256: str) -> bytes:
    return (responses_dir / (sha256 + ".json")).read_bytes()


def pages_key(pages: list[bytes]) -> str:
    return hashlib.sha256(b"".join(pages)).hexdigest()


class RecordingExtractor:  # T-JOB 6: records what it actually received
    def __init__(self) -> None:
        self._pages: list[bytes] = []
        self._opts: list[ExtractOptions] = []

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        self._pages = pages
        self._opts.append(opts)
        return Failure(FailureKind.MALFORMED, "recorded")

    def received(self) -> list[bytes]:
        return self._pages


class LocalExtractor:  # re-asks counted in the extractor itself
    def __init__(self, max_retries: int) -> None:
        self._attempt = 0
        self._max_retries = max_retries

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        self._attempt = 0
        for _ in range(self._max_retries + 1):
            self._attempt += 1
        return Failure(FailureKind.MALFORMED, str(self._attempt))
"""

PASS_MORE = """
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NamedTuple, TypedDict

from mdcontract import FailureKind, ModelExtraction
from mdcontract.extraction import ExtractionResult
from pydantic import JsonValue

from PKG.extract.rc import Extractor, ExtractOptions, ExtractOutcome, Failure, Runner, Success


def parse_model_output(text: str, page_count: int) -> ModelExtraction: ...
def to_result(model: ModelExtraction, page_count: int) -> ExtractionResult: ...
def fit(page: bytes, max_long_edge: int) -> bytes: ...
def should_retry(kind: FailureKind, attempt: int) -> bool: ...
def load_prompt(prompt_path: Path) -> str: ...
def failure_kind(response: dict[str, object], stop_reason: str | None) -> FailureKind: ...
def parse_response(text: str, page_count: int, document_type: str | None = None) -> Success: ...
def effort_of(effort: Literal["medium", "high"]) -> str: ...


class Point(NamedTuple):
    page: int
    max_long_edge: int


class RequestMeta(TypedDict):
    model_id: str
    request_id: str


def describe(point: Point, meta: RequestMeta, response: dict[str, JsonValue]) -> str:
    return str(point.page) + meta["model_id"] + str(len(response))


class RecordingWrapper:
    def __init__(self, inner: Extractor, responses_dir: Path) -> None:
        self._inner = inner
        self._responses_dir = responses_dir

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        return self._inner.extract(pages, opts)


class AnthropicLayer:
    def __init__(self, model_id: str, prompt_version: str, max_output_tokens: int) -> None:
        self.model_id = model_id
        self.prompt_version = prompt_version


@dataclass(frozen=True)
class ReplayExtractor:
    responses_dir: Path

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        return Failure(FailureKind.PROVIDER_ERROR, (self.responses_dir / "x").name)


class LocalRunnerExtractor:
    def __init__(self, runner: Runner, prompt: str, timeout_s: int) -> None:
        self._runner = runner
        self._prompt = prompt

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        text = self._runner.generate(self._prompt, pages, opts.max_long_edge)
        return Failure(FailureKind.MALFORMED, text[:20])


def _private_helper(path: Path, doc_id: str) -> None:
    return None
"""


def test_plan_shaped_code_passes(plant: Path) -> None:
    name = install(
        plant,
        {"extract/rc.py": PASS_RC, "extract/normal.py": PASS_NORMAL, "extract/more.py": PASS_MORE},
    )
    assert run_all(plant, name) == []
    normal = importlib.import_module(f"{name}.extract.normal")
    rc = importlib.import_module(f"{name}.extract.rc")
    opts = rc.ExtractOptions(None, 2296)
    fake = normal.RecordingExtractor()
    fake.extract([b"page"], opts)
    assert fake.received() == [b"page"]
    assert normal.LocalExtractor(2).extract([b"page"], opts).detail == "3"


def test_options_refuse_new_attributes(plant: Path) -> None:
    """E2: a frozen, slotted ExtractOptions refuses an attribute that code
    building options tries to attach (Codex final-review R1's path)."""
    name = install(plant, {"extract/rc.py": PASS_RC})
    rc = importlib.import_module(f"{name}.extract.rc")
    opts = rc.ExtractOptions(None, 2296)
    with pytest.raises(dataclasses.FrozenInstanceError):
        opts.max_long_edge = 1
    # A new name raises too: FrozenInstanceError, or on Python 3.12 a TypeError
    # from the slotted class's generated __setattr__. Either way nothing is set.
    with pytest.raises((dataclasses.FrozenInstanceError, TypeError)):
        opts.document_id = 123
    with pytest.raises(AttributeError):
        object.__setattr__(opts, "document_id", 123)
    assert not hasattr(opts, "__dict__")
    assert not hasattr(opts, "document_id")


# --- FAIL: what the checks decide ----------------------------------------------------

FAIL_CODEX_R1 = """
from dataclasses import dataclass

from mdcontract import DocType, FailureKind


@dataclass
class ExtractOptions:
    doc_type_hint: DocType | None
    max_long_edge: int
    document_id = 0


@dataclass(frozen=True)
class Failure:
    kind: FailureKind
    detail: str


class ExternalExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        return Failure(FailureKind.PROVIDER_ERROR, str(opts.document_id))
"""

EXPECTED_CODEX_R1 = [
    "ExtractOptions data attributes must be exactly ['doc_type_hint', 'max_long_edge']",
    "ExtractOptions must be a dataclass(frozen=True, slots=True)",
    "ExtractOptions field: 'document_id' contains identity words",
]

FAIL_RH = """
from pathlib import Path

from PKG.extract.rc import ExtractOptions, Failure
from mdcontract import FailureKind


class JobContext:
    def __init__(self) -> None:
        self.document_id = 0
        self.uploaded_name = ""


class ReplayExtractor:
    def __init__(self, responses_dir: Path, context: JobContext) -> None:
        self._responses_dir = responses_dir
        self._context = context
        self.current_document_id = ""

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        path = self._responses_dir / f"{self._context.document_id}.json"
        return Failure(FailureKind.PROVIDER_ERROR, f"{path.name} {self._context.uploaded_name}")
"""

EXPECTED_RH = [
    "JobContext: self.document_id: 'document_id'",
    "JobContext: self.uploaded_name: 'uploaded_name'",
    "ReplayExtractor: self.current_document_id: 'current_document_id'",
]

FAIL_RA = """
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    doc_type_hint: str | None
    max_long_edge: int
    doc_id: int = 0


@dataclass(frozen=True)
class JobOptions(ExtractOptions):
    document_id: int = 0
    job_id: int = 0


class Outcome: ...


class ReplayExtractor:
    def __init__(self, responses_dir: Path, document_id: int) -> None: ...
    def prepare(self, document_id: int, job_id: int) -> None: ...
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Outcome: ...
    def __call__(self, pages: list[bytes], opts: ExtractOptions, doc_id: int) -> Outcome: ...


def extract_document(pages: list[bytes], opts: ExtractOptions, document_id: int) -> Outcome: ...
"""

EXPECTED_RA = [
    "ExtractOptions field: 'doc_id'",
    "ExtractOptions data attributes must be exactly",
    "JobOptions field: 'document_id'",
    "JobOptions field: 'job_id'",
    "JobOptions inherits ExtractOptions",
    "ReplayExtractor.__init__: 'document_id'",
    "ReplayExtractor.prepare: 'document_id'",
    "ReplayExtractor.prepare: 'job_id'",
    "ReplayExtractor.__call__: 'doc_id'",
    "extract_document: 'document_id'",
]

FAIL_SIGNATURE_BASE = """
class WideBase:
    def extract(self, pages, opts, document_id=None, file_name=None, conn=None):
        return None
"""

FAIL_SIGNATURE = """
from dataclasses import dataclass

from django.db import connection

from PKG.base import WideBase
from PKG.extract.rc import ExtractOptions, ExtractOutcome


@dataclass(frozen=True)
class ReplayOpts(ExtractOptions):
    file_name: str = ""


class ReplayExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome:
        connection.cursor()
        raise NotImplementedError


class Inherits(WideBase):
    pass


class Outer:
    class Inner:
        def extract(
            self, pages: list[bytes], opts: ExtractOptions, document_id: int
        ) -> ExtractOutcome: ...


def _impl(pages: list[bytes], opts: ExtractOptions, prompt: str) -> ExtractOutcome: ...


extract = _impl


def extract_one(pages: list[bytes], opts: ExtractOptions, documentId: str) -> ExtractOutcome: ...


def read_pages(upload_seq: int, basename: str, db_path: str) -> list[bytes]: ...
"""

EXPECTED_SIGNATURE = [
    "ReplayOpts field: 'file_name'",
    "ReplayOpts inherits ExtractOptions",
    "Inherits.extract: must take exactly (pages, opts)",
    "Outer.Inner.extract: must take exactly (pages, opts)",
    "extract: must take exactly (pages, opts), got ('pages', 'opts', 'prompt')",
    "extract_one: 'documentId'",
    "read_pages: 'upload_seq'",
    "read_pages: 'basename'",
    "read_pages: 'db_path'",
    "extractor code reaches django.db",
]


@pytest.mark.parametrize(
    ("modules", "expected"),
    [
        ({"extract/r1.py": FAIL_CODEX_R1}, EXPECTED_CODEX_R1),
        ({"extract/rc.py": PASS_RC, "extract/rh.py": FAIL_RH}, EXPECTED_RH),
        ({"extract/ra.py": FAIL_RA}, EXPECTED_RA),
        (
            {
                "base.py": FAIL_SIGNATURE_BASE,
                "extract/rc.py": PASS_RC,
                "extract/sig.py": FAIL_SIGNATURE,
            },
            EXPECTED_SIGNATURE,
        ),
    ],
    ids=["codex-R1", "RH", "RA", "signatures-and-imports"],
)
def test_violations_fail(plant: Path, modules: dict[str, str], expected: list[str]) -> None:
    name = install(plant, modules)
    joined = "\n".join(run_all(plant, name))
    missing = [e for e in expected if e not in joined]
    assert missing == [], joined


@pytest.mark.parametrize(
    "source",
    [
        "def fetch(case_pk: int) -> None: ...",
        "class Ticket:\n    doc_id: str\n",
        "class Ticket:\n    upload_seq = 0\n",
        "class Ticket:\n    def __init__(self) -> None:\n        self.job_id = 0\n",
        "class Ticket:\n    def note(self, n: int) -> None:\n        self.cursor = n\n",
    ],
)
def test_planted_word_shapes(source: str) -> None:
    assert es.check_source(source, "x.py"), source


OPTIONS_OK = """
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    doc_type_hint: str | None
    max_long_edge: int
"""


@pytest.mark.parametrize(
    ("extract_source", "expected"),
    [
        (
            "class E:\n    def extract(self, pages: list[str], opts: ExtractOptions) -> None: ...",
            "pages must be list[bytes]",
        ),
        (
            "class E:\n    def extract(self, pages: list[bytes], opts: dict[str, str]) -> None:"
            " ...",
            "opts must be the ExtractOptions class",
        ),
        (
            "def extract(pages: list[bytes], opts: ExtractOptions, *, n: int = 0) -> None: ...",
            "must take exactly (pages, opts)",
        ),
        (
            "class _Impl:\n    def extract(self, pages: list[bytes], opts: ExtractOptions, d: str)"
            " -> None: ...",
            "must take exactly (pages, opts)",
        ),
    ],
)
def test_runtime_signature_shapes_fail(plant: Path, extract_source: str, expected: str) -> None:
    module = "from PKG.extract.opts import ExtractOptions\n\n" + extract_source + "\n"
    name = install(plant, {"extract/opts.py": OPTIONS_OK, "extract/e.py": module})
    joined = "\n".join(run_all(plant, name))
    assert expected in joined, joined


@pytest.mark.parametrize(
    ("options_source", "expected"),
    [
        (
            OPTIONS_OK.replace("frozen=True, slots=True", "frozen=True"),
            "must be a dataclass(frozen=True, slots=True)",
        ),
        (
            OPTIONS_OK.replace("    doc_type_hint: str | None\n", ""),
            "data attributes must be exactly",
        ),
    ],
)
def test_runtime_options_shapes_fail(plant: Path, options_source: str, expected: str) -> None:
    module = (
        "from PKG.extract.opts import ExtractOptions\n\n"
        "def extract(pages: list[bytes], opts: ExtractOptions) -> None: ...\n"
    )
    name = install(plant, {"extract/opts.py": options_source, "extract/e.py": module})
    joined = "\n".join(run_all(plant, name))
    assert expected in joined, joined


# --- final re-reviews: reached through other objects (must fail) ----------------------

FAIL_REVIEW_R4 = {
    # Codex R1: extract re-exported from another application module
    "codex-R1-reexport": {
        "extract/opts.py": OPTIONS_OK,
        "adapter.py": (
            "from PKG.extract.opts import ExtractOptions\n\n"
            "def extract(pages: list[bytes], opts: ExtractOptions, document_id: int = 0) -> int:\n"
            "    return document_id\n"
        ),
        "extract/__init__.py": "from PKG.adapter import extract as extract\n",
    },
    # RJ: partialmethod, partial and __call__ objects
    "RJ-partialmethod": {
        "extract/opts.py": OPTIONS_OK,
        "extract/replay.py": (
            "import functools\n\nfrom PKG.extract.opts import ExtractOptions\n\n\n"
            "def _read(self: object, pages: list[bytes], opts: ExtractOptions, label: str = '')"
            " -> str:\n    return label\n\n\n"
            "class ReplayExtractor:\n    extract = functools.partialmethod(_read)\n"
        ),
    },
    "RJ-partial": {
        "extract/opts.py": OPTIONS_OK,
        "extract/replay.py": (
            "import functools\n\nfrom PKG.extract.opts import ExtractOptions\n\n\n"
            "def _impl(pages: list[bytes], opts: ExtractOptions, label: str = '') -> str:\n"
            "    return label\n\n\nextract = functools.partial(_impl, label='x')\n"
        ),
    },
    "RJ-call-object": {
        "extract/opts.py": OPTIONS_OK,
        "extract/replay.py": (
            "from PKG.extract.opts import ExtractOptions\n\n\n"
            "class _Wide:\n"
            "    def __call__(self, pages: list[bytes], opts: ExtractOptions, label: str = '')"
            " -> str:\n        return label\n\n\n"
            "extract = _Wide()\n\n\nclass ReplayExtractor:\n    extract = _Wide()\n"
        ),
    },
    # RK: options defined outside the package, re-exported, or with a base class
    "RK-outside": {
        "options.py": (
            "from dataclasses import dataclass\n\n\n@dataclass\nclass ExtractOptions:\n"
            "    doc_type_hint: str | None\n    max_long_edge: int\n    document_id: int = 0\n"
        ),
        "extract/__init__.py": "from PKG.options import ExtractOptions as ExtractOptions\n",
        "extract/replay.py": (
            "from PKG.options import ExtractOptions\n\n\nclass ReplayExtractor:\n"
            "    def extract(self, pages: list[bytes], opts: ExtractOptions) -> int:\n"
            "        return opts.document_id\n"
        ),
    },
    "RK-base": {
        "base.py": "class OptionsBase:\n    document_id = 0\n",
        "extract/opts.py": (
            "from dataclasses import dataclass\n\nfrom PKG.base import OptionsBase\n\n\n"
            "@dataclass(frozen=True, slots=True)\nclass ExtractOptions(OptionsBase):\n"
            "    doc_type_hint: str | None\n    max_long_edge: int\n"
        ),
        "extract/replay.py": (
            "from PKG.extract.opts import ExtractOptions\n\n\nclass ReplayExtractor:\n"
            "    def extract(self, pages: list[bytes], opts: ExtractOptions) -> int:\n"
            "        return opts.max_long_edge\n"
        ),
    },
}

EXPECTED_REVIEW_R4 = {
    "codex-R1-reexport": [
        "extract: must take exactly (pages, opts), got ('pages', 'opts', 'document_id')"
    ],
    "RJ-partialmethod": [
        "ReplayExtractor.extract: must take exactly (pages, opts), got ('pages', 'opts', 'label')"
    ],
    "RJ-partial": ["extract: must take exactly (pages, opts), got ('pages', 'opts', 'label')"],
    "RJ-call-object": [
        "replay:0: extract: must take exactly (pages, opts), got ('pages', 'opts', 'label')",
        "ReplayExtractor.extract: must take exactly (pages, opts), got ('pages', 'opts', 'label')",
    ],
    "RK-outside": [
        "ExtractOptions is defined outside",
        "ExtractOptions must be defined in",
        "ExtractOptions must be a dataclass(frozen=True, slots=True)",
        "data attributes must be exactly",
    ],
    "RK-base": [
        "ExtractOptions may have no base classes, has ['OptionsBase']",
        "data attributes must be exactly ['doc_type_hint', 'max_long_edge'], got ['doc_type_hint', "
        "'document_id', 'max_long_edge']",
    ],
}


@pytest.mark.parametrize("case", sorted(FAIL_REVIEW_R4))
def test_reached_through_other_objects_fails(plant: Path, case: str) -> None:
    name = install(plant, FAIL_REVIEW_R4[case])
    joined = "\n".join(run_all(plant, name))
    missing = [e for e in EXPECTED_REVIEW_R4[case] if e not in joined]
    assert missing == [], joined


# --- final re-reviews: correct code in other spellings (must pass) ----------------------

PASS_REVIEW_R4 = {
    # Codex R2: a forward reference in a string annotation
    "codex-R2-string-annotation": {
        "extract/probe.py": (
            "from dataclasses import dataclass\n\n\n"
            'def extract(pages: list[bytes], opts: "ExtractOptions") -> int:\n'
            "    return len(pages)\n\n\n"
            "@dataclass(frozen=True, slots=True)\nclass ExtractOptions:\n"
            "    doc_type_hint: str | None\n    max_long_edge: int\n"
        ),
    },
    # Codex R2: import aliases for dataclass and for the options class
    "codex-R2-aliases": {
        "extract/opts.py": (
            "from dataclasses import dataclass as dc\n\n\n"
            "@dc(frozen=True, slots=True)\nclass ExtractOptions:\n"
            "    doc_type_hint: str | None\n    max_long_edge: int\n"
        ),
        "extract/replay.py": (
            "from PKG.extract.opts import ExtractOptions as EO\n\n\nclass ReplayExtractor:\n"
            "    def extract(self, pages: list[bytes], opts: EO) -> int:\n"
            "        return opts.max_long_edge\n"
        ),
    },
    # RI: the contract's field names in a wire shape (doc_number)
    "RI-doc-number": {
        "extract/opts.py": OPTIONS_OK,
        "extract/wire.py": (
            "from pydantic import BaseModel\n\n\nclass WireField(BaseModel):\n"
            "    status: str\n    value: str\n    evidence_text: str\n    page: int\n\n\n"
            "class WireHeader(BaseModel):\n    doc_number: WireField\n"
            "    issue_date: WireField\n    po_number: WireField\n\n\n"
            "def number_text(doc_number: str | None) -> str:\n    return doc_number or ''\n"
        ),
    },
}


@pytest.mark.parametrize("case", sorted(PASS_REVIEW_R4))
def test_other_spellings_of_correct_code_pass(plant: Path, case: str) -> None:
    name = install(plant, PASS_REVIEW_R4[case])
    assert run_all(plant, name) == []


@pytest.mark.parametrize(
    "name",
    ["doc_type", "doc_type_hint", "document_type", "model_id", "sha256", "request_id", "page"],
)
def test_names_without_identity_words_pass(name: str) -> None:
    assert es.identity_words(name) == []


# --- E2 across the repository: no subclasses -------------------------------------------


def _tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")


OPTIONS_BASE = {
    "mda/__init__.py": "",
    "mda/extract/__init__.py": "from mda.extract.base import ExtractOptions as Reexported\n",
    "mda/extract/base.py": """
        from dataclasses import dataclass

        @dataclass(frozen=True, slots=True)
        class ExtractOptions:
            doc_type_hint: str | None
            max_long_edge: int
    """,
}


@pytest.mark.parametrize(
    "source",
    [
        "from mda.extract.base import ExtractOptions\nclass A(ExtractOptions):\n    pass\n",
        "from mda.extract import base\nclass A(base.ExtractOptions):\n    pass\n",
        "from mda.extract import Reexported\nclass A(Reexported):\n    pass\n",
        "from mda.extract.base import ExtractOptions\nO = ExtractOptions\nclass A(O):\n    pass\n",
        "from mda.helper import Middle\nclass A(Middle):\n    pass\n",
    ],
)
def test_options_subclass_anywhere_fails(tmp_path: Path, source: str) -> None:
    _tree(
        tmp_path,
        {
            **OPTIONS_BASE,
            "mda/helper.py": "from mda.extract.base import ExtractOptions as Base\n"
            "class Middle(Base):\n    pass\n",
            "mda/jobs.py": source,
        },
    )
    found = es.options_subclasses(tmp_path, repo_files(tmp_path))
    assert any(v.path == "mda/jobs.py" for v in found), [str(v) for v in found]


def test_options_without_subclasses_pass(tmp_path: Path) -> None:
    _tree(tmp_path, {**OPTIONS_BASE, "mda/jobs.py": "from mda.extract import Reexported\n"})
    assert es.options_subclasses(tmp_path, repo_files(tmp_path)) == []


# --- E4 import closure -----------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "from django.db import connection",
        "from django.apps import apps",
        "import sqlite3",
        "from mda import jobs",
        "from mda.ledger import approve",
        "from mda.web import views",
        "from mda.models import Document",
        "from django.conf import settings",
        "import importlib\nm = importlib.import_module(name)",
    ],
)
def test_closure_planted(tmp_path: Path, line: str) -> None:
    _tree(
        tmp_path,
        {
            "mda/__init__.py": "",
            "mda/extract/__init__.py": "",
            "mda/extract/replay.py": line + "\n",
            "mda/jobs.py": "",
            "mda/ledger.py": "",
            "mda/web/__init__.py": "",
            "mda/web/views.py": "",
            "mda/models.py": "",
        },
    )
    assert es.check_closure(tmp_path), line


def test_closure_allows_pure_helpers(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "mda/__init__.py": "",
            "mda/extract/__init__.py": "import json\nimport threading\nfrom pathlib import Path\n",
            "mda/extract/replay.py": "from mda import normalize\nimport hashlib\n",
            "mda/normalize.py": "from fractions import Fraction\n",
        },
    )
    assert es.check_closure(tmp_path) == []


# --- E5 private names outside the package -----------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "from mda.extract.replay import _extract_for",
        "from mda.extract import _impl",
        "import mda.extract.replay\nx = mda.extract.replay._extract_for",
        "from .extract.replay import _extract_for",
    ],
)
def test_private_use_outside_is_caught(tmp_path: Path, line: str) -> None:
    _tree(tmp_path, {"mda/__init__.py": "", "mda/jobs.py": line + "\n"})
    assert es.check_private_use(tmp_path), line


def test_public_use_and_inside_use_pass(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "mda/__init__.py": "",
            "mda/extract/replay.py": "from mda.extract.base import _helper\n",
            "mda/jobs.py": "from mda.extract import ReplayExtractor, __doc__\n",
        },
    )
    assert es.check_private_use(tmp_path) == []


def _ruff(source: str, tmp_path: Path, rule: str) -> str:
    target = tmp_path / "jobs.py"
    target.write_text(source, encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(REPO_ROOT / "pyproject.toml"),
            "--select",
            rule,
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout


def test_private_attribute_writes_need_a_counted_noqa(tmp_path: Path) -> None:
    """setattr with a constant name falls to B010; the attribute form to SLF001;
    silencing either needs a noqa comment, which test_type_escapes counts."""
    assert "B010" in _ruff("setattr(extractor, '_uploaded_name', 'x')\n", tmp_path, "B010")
    assert "SLF001" in _ruff("extractor._uploaded_name = 'x'\n", tmp_path, "SLF001")


# --- last round (adjudication 5): A to F ------------------------------------------------
#
# Each failing case fails for one reason and has a passing twin that differs in one
# place. Runtime messages carry line 0 (``module:0: ...``); the source layer's
# messages carry the line and say ``(source)``.

TYPES_OK = """
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    doc_type_hint: str | None
    max_long_edge: int


@dataclass(frozen=True)
class Failure:
    detail: str
"""

R1_LOCAL = """
from PKG.extract.opts import ExtractOptions


def extract(pages: list[bytes], opts: ExtractOptions, n: int) -> int:
    return n
"""

R1_LOCAL_OK = """
from PKG.extract.opts import ExtractOptions


def extract(pages: list[bytes], opts: ExtractOptions) -> int:
    return len(pages)
"""

RL_REPLAY = """
from PKG.extract.types import ExtractOptions, Failure


class ReplayExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions, label: str = "") -> Failure:
        return Failure(f"{len(pages)} {opts.max_long_edge} {label}")
"""

RL_CORE_TYPES = """
from dataclasses import dataclass


@dataclass
class ExtractOptions:
    doc_type_hint: str | None
    max_long_edge: int
    reference: int = 0


@dataclass(frozen=True)
class Failure:
    detail: str
"""

RL_CORE_REPLAY = """
from PKG.extract.core.types import ExtractOptions, Failure


class ReplayExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        return Failure(f"{len(pages)} {opts.max_long_edge} {opts.reference}")
"""

OUTSIDE_WIDE = """
from PKG.extract.opts import ExtractOptions


class LocalExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions, document_id: int) -> int:
        return document_id
"""

OUTSIDE_OK = """
from PKG.extract.opts import ExtractOptions


class LocalExtractor:
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> int:
        return len(pages)
"""

R3_LOCAL = """
from __future__ import annotations

from typing import TYPE_CHECKING

from PKG.extract.opts import ExtractOptions

if TYPE_CHECKING:
    from mdcontract import ExtractionResult


def extract(pages: list[bytes], opts: ExtractOptions) -> ExtractionResult | None:
    return None
"""

OPTS_UNDER_TYPE_CHECKING = """
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PKG.extract.opts import ExtractOptions


def extract(pages: list[bytes], opts: ExtractOptions) -> int:
    return len(pages)
"""

# EXTRA becomes a third parameter (wide) or nothing (correct).
RM_PLATFORM = """
import sys

from PKG.extract.types import ExtractOptions, Failure

if sys.platform == "win32":

    class LocalExtractor:
        def extract(self, pages: list[bytes], opts: ExtractOptionsEXTRA) -> Failure:
            return Failure(str(len(pages)))
"""

RM_FIND_SPEC = """
import importlib.util

from PKG.extract.types import ExtractOptions, Failure

if importlib.util.find_spec("no_such_runner_module") is not None:

    class LocalExtractor:
        def extract(self, pages: list[bytes], opts: ExtractOptionsEXTRA) -> Failure:
            return Failure(str(len(pages)))
"""

CLASS_IN_FUNCTION = """
from PKG.extract.types import ExtractOptions, Failure


def make() -> type:
    class Inner:
        def extract(self, pages: list[bytes], opts: ExtractOptionsEXTRA) -> Failure:
            return Failure(str(len(pages)))

    return Inner
"""

DEF_IN_FUNCTION = """
from PKG.extract.types import ExtractOptions, Failure


def make() -> object:
    def extract(pages: list[bytes], opts: ExtractOptionsEXTRA) -> Failure:
        return Failure(str(len(pages)))

    return extract
"""

ASYNC_METHOD = """
from PKG.extract.types import ExtractOptions, Failure


class LocalExtractor:
    async def extract(self, pages: list[bytes], opts: ExtractOptionsEXTRA) -> Failure:
        return Failure(str(len(pages)))
"""

STATIC_METHOD = """
from PKG.extract.types import ExtractOptions, Failure


class LocalExtractor:
    @staticmethod
    def extract(FIRSTpages: list[bytes], opts: ExtractOptions) -> Failure:
        return Failure(str(len(pages)))
"""

CLASS_METHOD = """
from PKG.extract.types import ExtractOptions, Failure


class LocalExtractor:
    @classmethod
    def extract(FIRSTpages: list[bytes], opts: ExtractOptions) -> Failure:
        return Failure(str(len(pages)))
"""

OPTIONS_IN_BRANCH = """
import sys
from dataclasses import dataclass

if sys.version_info >= (3, 12):

    @dataclass(frozen=True, slots=True)
    class ExtractOptions:
        doc_type_hint: str | None
        max_long_edge: int
"""

DECORATED = """
import functools
from collections.abc import Callable

from PKG.extract.types import ExtractOptions, Failure


def logged(fn: Callable[..., Failure]) -> Callable[..., Failure]:
    WRAPS
    def wrapper(*args: object, **kwargs: object) -> Failure:
        return fn(*args, **kwargs)

    return wrapper


class LocalExtractor:
    @logged
    def extract(self, pages: list[bytes], opts: ExtractOptions) -> Failure:
        return Failure(str(len(pages)))
"""


def _extra(text: str, *, wide: bool) -> str:
    return text.replace("EXTRA", ', label: str = ""' if wide else "")


def _first(text: str, first: str) -> str:
    return text.replace("FIRST", first)


def _wraps(*, used: bool) -> str:
    return DECORATED.replace("    WRAPS\n", "    @functools.wraps(fn)\n" if used else "")


SIG = "must take exactly (pages, opts), got"
SOURCE_LABEL = f"(source): {SIG} ('pages', 'opts', 'label')"
OUTSIDE_CLASS_HINT = (
    "is defined outside the application: if it is not an extractor,"
    " import the module and use module.Name"
)
OUTSIDE_INSTANCE_HINT = (
    "is defined outside the application: if it is not an extractor,"
    " do not keep an instance of it as a module attribute"
)

FAIL_ROUND5: dict[str, dict[str, str]] = {
    # A (Codex R1): a wide extract function in a folder without __init__.py, and
    # the same folder with __init__.py (a control the earlier check already caught).
    # Round 7 (adjudication 6, rule R): a folder without __init__.py is itself a
    # violation, and the walk no longer imports its files.
    "A-R1-no-init-function": {"extract/opts.py": OPTIONS_OK, "extract/backends/local.py": R1_LOCAL},
    "A-R1-with-init-function": {
        "extract/opts.py": OPTIONS_OK,
        "extract/backends/__init__.py": "",
        "extract/backends/local.py": R1_LOCAL,
    },
    # A (RL): a wide extract method, and unfrozen three-field options, in such a folder
    "A-RL-no-init-method": {"extract/types.py": TYPES_OK, "extract/providers/replay.py": RL_REPLAY},
    "A-RL-with-init-method": {
        "extract/types.py": TYPES_OK,
        "extract/providers/__init__.py": "",
        "extract/providers/replay.py": RL_REPLAY,
    },
    "A-RL-no-init-options": {
        "extract/core/types.py": RL_CORE_TYPES,
        "extract/core/replay.py": RL_CORE_REPLAY,
    },
    "A-RL-with-init-options": {
        "extract/core/__init__.py": "",
        "extract/core/types.py": RL_CORE_TYPES,
        "extract/core/replay.py": RL_CORE_REPLAY,
    },
    # Moved from PASS_ROUND5 in round 7 (rule R): correct code in a folder without
    # __init__.py; the twins with __init__.py are in PASS_ROUND5
    "A-no-init-correct": {"extract/opts.py": OPTIONS_OK, "extract/backends/local.py": R1_LOCAL_OK},
    "A-no-init-options-correct": {
        "extract/core/types.py": TYPES_OK,
        "extract/core/replay.py": RL_CORE_REPLAY,
    },
    # A: a file whose path forms no module name, and a file shadowed by a package
    "A-unnamed-file": {"extract/opts.py": OPTIONS_OK, "extract/local.v2.py": R1_LOCAL_OK},
    "A-shadowed-file": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": R1_LOCAL_OK,
        "extract/local/__init__.py": "",
    },
    # B (Codex R2): a class from outside the application with a wide extract,
    # re-exported by name, and an instance of it kept as a module attribute
    "B-R2-reexport-wide": {
        "OUTSIDE": OUTSIDE_WIDE,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "from PKG_outside import LocalExtractor as LocalExtractor\n",
    },
    "B-R2-instance-wide": {
        "OUTSIDE": OUTSIDE_WIDE,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "import PKG_outside\n\nbackend = PKG_outside.LocalExtractor()\n",
    },
    # B: a library class that happens to have extract, imported by name
    "B-library-class-by-name": {
        "extract/archive.py": (
            "from zipfile import ZipFile\n\n\n"
            "def names(archive: ZipFile) -> list[str]:\n    return archive.namelist()\n"
        ),
    },
    # C (RM): a wide extract under a branch that is false on macOS and Linux alike
    "C-RM-platform-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(RM_PLATFORM, wide=True),
    },
    "C-RM-find-spec-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(RM_FIND_SPEC, wide=True),
    },
    # C (RL Minor 3): a class defined in a function, and a def extract in a function
    "C-class-in-function-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(CLASS_IN_FUNCTION, wide=True),
    },
    "C-def-in-function-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(DEF_IN_FUNCTION, wide=True),
    },
    # C: async def, staticmethod with a self, classmethod without a cls
    "C-async-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(ASYNC_METHOD, wide=True),
    },
    "C-staticmethod-with-self": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _first(STATIC_METHOD, "self, "),
    },
    "C-classmethod-without-cls": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _first(CLASS_METHOD, ""),
    },
    # D: options under a branch (true here), and options defined twice in one module
    "D-options-in-branch": {"extract/opts.py": OPTIONS_IN_BRANCH},
    "D-options-twice": {
        "extract/opts.py": OPTIONS_OK
        + OPTIONS_OK.replace("from dataclasses import dataclass\n", "")
    },
    # E (Codex R3's twin): the return type under TYPE_CHECKING, pages of the wrong type
    "E-R3-pages-wrong": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": R3_LOCAL.replace("pages: list[bytes]", "pages: list[str]"),
    },
    # E (RL Minor 4): the options class imported only under TYPE_CHECKING
    "E-opts-under-type-checking": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": OPTS_UNDER_TYPE_CHECKING,
    },
    # F (RL Minor 4): a decorator that wraps extract in (*args, **kwargs) without wraps
    "F-decorator-without-wraps": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _wraps(used=False),
    },
}


def _no_init(folder: str) -> str:
    """The placement rule's message for a folder without __init__.py."""
    return f"/{folder}/__init__.py (the import walk does not enter a folder without it)"


EXPECTED_ROUND5: dict[str, list[str]] = {
    "A-R1-no-init-function": [_no_init("extract/backends")],
    "A-R1-with-init-function": [f"backends.local:0: extract: {SIG} ('pages', 'opts', 'n')"],
    "A-RL-no-init-method": [_no_init("extract/providers")],
    "A-RL-with-init-method": [
        f"providers.replay:0: ReplayExtractor.extract: {SIG} ('pages', 'opts', 'label')"
    ],
    "A-RL-no-init-options": [_no_init("extract/core")],
    "A-RL-with-init-options": [
        "core.types.ExtractOptions:0: ExtractOptions must be a dataclass(frozen=True, slots=True)",
        "data attributes must be exactly ['doc_type_hint', 'max_long_edge'], got "
        "['doc_type_hint', 'max_long_edge', 'reference']",
    ],
    "A-no-init-correct": [_no_init("extract/backends")],
    "A-no-init-options-correct": [_no_init("extract/core")],
    "A-unnamed-file": [
        "local.v2.py: not reached by the import walk (its path forms no module name)"
    ],
    "A-shadowed-file": [
        "local.py: not reached by the import walk (module ",
        ".extract.local is not loaded from this file)",
    ],
    "B-R2-reexport-wide": [
        f"LocalExtractor.extract: {SIG} ('pages', 'opts', 'document_id')",
        OUTSIDE_CLASS_HINT,
    ],
    "B-R2-instance-wide": [
        f"backend.extract: {SIG} ('pages', 'opts', 'document_id')",
        OUTSIDE_INSTANCE_HINT,
    ],
    "B-library-class-by-name": [
        f"ZipFile.extract: {SIG} ('member', 'path', 'pwd')",
        f"zipfile.ZipFile {OUTSIDE_CLASS_HINT}",
    ],
    "C-RM-platform-wide": [f"LocalExtractor.extract {SOURCE_LABEL}"],
    "C-RM-find-spec-wide": [f"LocalExtractor.extract {SOURCE_LABEL}"],
    "C-class-in-function-wide": [f"make.<locals>.Inner.extract {SOURCE_LABEL}"],
    "C-def-in-function-wide": [f"make.<locals>.extract {SOURCE_LABEL}"],
    "C-async-wide": [f"LocalExtractor.extract {SOURCE_LABEL}"],
    "C-staticmethod-with-self": [
        f"LocalExtractor.extract (source): {SIG} ('self', 'pages', 'opts')"
    ],
    "C-classmethod-without-cls": [f"LocalExtractor.extract (source): {SIG} ('opts',)"],
    "D-options-in-branch": [
        "ExtractOptions must be defined at the top level of a module, not under a condition"
    ],
    "D-options-twice": ["ExtractOptions is defined 2 times in the package source"],
    "E-R3-pages-wrong": ["local:0: extract: pages must be list[bytes]"],
    "E-opts-under-type-checking": [
        "local:0: extract: the opts annotation does not resolve",
        "import ExtractOptions outside TYPE_CHECKING",
    ],
    "F-decorator-without-wraps": [
        f"LocalExtractor.extract: {SIG} ('*args', '**kwargs')",
        "if a decorator wraps extract, use functools.wraps on the wrapper",
    ],
}

PASS_ROUND5: dict[str, dict[str, str]] = {
    # A: a file name without a dot; the same module file with no package shadowing it
    "A-named-file": {"extract/opts.py": OPTIONS_OK, "extract/local_v2.py": R1_LOCAL_OK},
    "A-unshadowed-file": {"extract/opts.py": OPTIONS_OK, "extract/local.py": R1_LOCAL_OK},
    # Round 7 (rule R): the twins of A-no-init-correct and A-no-init-options-correct
    # (moved to FAIL_ROUND5), each with the folder's __init__.py
    "A-with-init-correct": {
        "extract/opts.py": OPTIONS_OK,
        "extract/backends/__init__.py": "",
        "extract/backends/local.py": R1_LOCAL_OK,
    },
    "A-with-init-options-correct": {
        "extract/core/__init__.py": "",
        "extract/core/types.py": TYPES_OK,
        "extract/core/replay.py": RL_CORE_REPLAY,
    },
    # B: the same classes with a correct extract
    "B-R2-reexport-correct": {
        "OUTSIDE": OUTSIDE_OK,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "from PKG_outside import LocalExtractor as LocalExtractor\n",
    },
    "B-R2-instance-correct": {
        "OUTSIDE": OUTSIDE_OK,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "import PKG_outside\n\nbackend = PKG_outside.LocalExtractor()\n",
    },
    # B: the library class used through its module
    "B-library-module": {
        "extract/archive.py": (
            "import zipfile\n\n\n"
            "def names(archive: zipfile.ZipFile) -> list[str]:\n    return archive.namelist()\n"
        ),
    },
    # C: the same shapes with a correct extract
    "C-RM-platform-correct": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(RM_PLATFORM, wide=False),
    },
    "C-RM-find-spec-correct": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(RM_FIND_SPEC, wide=False),
    },
    "C-class-in-function-correct": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(CLASS_IN_FUNCTION, wide=False),
    },
    "C-def-in-function-correct": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(DEF_IN_FUNCTION, wide=False),
    },
    "C-async-correct": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _extra(ASYNC_METHOD, wide=False),
    },
    "C-staticmethod": {"extract/types.py": TYPES_OK, "extract/local.py": _first(STATIC_METHOD, "")},
    "C-classmethod": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _first(CLASS_METHOD, "cls, "),
    },
    # D: options defined once, at the top level
    "D-options-once": {"extract/opts.py": OPTIONS_OK},
    # E (Codex R3): only the return type under TYPE_CHECKING
    "E-R3-return-type-checking": {"extract/opts.py": OPTIONS_OK, "extract/local.py": R3_LOCAL},
    # E: the options class imported outside TYPE_CHECKING
    "E-opts-imported": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": OPTS_UNDER_TYPE_CHECKING.replace(
            "if TYPE_CHECKING:\n    from PKG", "from PKG"
        ),
    },
    # F: the same decorator with functools.wraps
    "F-decorator-with-wraps": {"extract/types.py": TYPES_OK, "extract/local.py": _wraps(used=True)},
    # B: walking the module attributes does not evaluate a lazy proxy
    "B-lazy-object": {
        "extract/settings_view.py": (
            "from django.utils.functional import SimpleLazyObject\n\n\n"
            "def _never() -> int:\n    raise RuntimeError('evaluated')\n\n\n"
            "limits = SimpleLazyObject(_never)\n"
        ),
    },
}


def install_with_outside(root: Path, modules: dict[str, str]) -> str:
    """``install``, plus a module outside the application written at ``root`` as
    ``<package>_outside`` from the ``OUTSIDE`` key (``PKG_outside`` in the texts).
    Its name starts with ``planted_``, so the ``plant`` fixture removes it from
    ``sys.modules`` after the test."""
    name = install(root, {k: v for k, v in modules.items() if k != "OUTSIDE"})
    if "OUTSIDE" in modules:
        text = textwrap.dedent(modules["OUTSIDE"]).replace("PKG", name)
        (root / f"{name}_outside.py").write_text(text, encoding="utf-8")
    return name


@pytest.mark.parametrize("case", sorted(FAIL_ROUND5))
def test_last_round_violations_fail(plant: Path, case: str) -> None:
    name = install_with_outside(plant, FAIL_ROUND5[case])
    joined = "\n".join(run_all(plant, name))
    missing = [e for e in EXPECTED_ROUND5[case] if e not in joined]
    assert missing == [], joined


@pytest.mark.parametrize("case", sorted(PASS_ROUND5))
def test_last_round_correct_code_passes(plant: Path, case: str) -> None:
    name = install_with_outside(plant, PASS_ROUND5[case])
    assert run_all(plant, name) == []


def test_last_round_import_failure_propagates(plant: Path) -> None:
    """A: a module that cannot be imported ends the check with its exception; it
    is not skipped."""
    modules = {
        "extract/sub/__init__.py": "",
        "extract/sub/broken.py": "raise ImportError('probe')\n",
    }
    name = install(plant, modules)
    with pytest.raises(ImportError, match="probe"):
        run_all(plant, name)


def test_last_round_import_failure_without_init_is_placement(plant: Path) -> None:
    """Round 7 (rule R; this was the ``no-init`` case of the test above): in a
    folder without __init__.py the module is not imported, and the folder is a
    placement violation."""
    name = install(plant, {"extract/sub/broken.py": "raise ImportError('probe')\n"})
    joined = "\n".join(run_all(plant, name))
    assert _no_init("extract/sub") in joined, joined


# --- round 7 (adjudication 6): placement rule R, E3 under branches, E2 body, -----------
# --- the receiver's name, extract as a class, __slots__, and two messages --------------
#
# Each failing case has a passing twin in PASS_ROUND7 named in its comment, differing
# in one place. Branch conditions are false on macOS and Linux alike
# (sys.platform == "win32"). Keys: "OUTSIDE" is a module outside the application, and
# NO_EXTRACT_INIT leaves the extract folder without __init__.py.

NO_EXTRACT_INIT = "NO_EXTRACT_INIT"

CODEX1_WIDE_LOCAL = """
def extract(pages: str, opts: int) -> int:
    return 0
"""

CODEX9_HELPER = """
def scale(edge: int) -> int:
    return edge * 2
"""

CODEX9_USE = """
from PKG.extract.backends import local


def doubled(edge: int) -> int:
    return local.scale(edge)
"""

# WORD becomes an identity word (fail) or a neutral name (pass).
I1_FUNCTION = """
import sys

if sys.platform == "win32":

    def load_runner(model_dir: str, WORD: int) -> str:
        return model_dir
"""

I1_TRY_ELSE = """
try:
    import no_such_runner_module
except ImportError:
    no_such_runner_module = None
else:

    def load_runner(model_dir: str, WORD: int) -> str:
        return model_dir
"""

I1_FIELD = """
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class RunnerConfig:
    model_id: str
    if sys.platform == "win32":
        WORD: int = 0
"""

I1_METHOD_PARAM = """
import sys


class LocalRunner:
    if sys.platform == "win32":

        def generate(self, prompt: str, WORD: int) -> str:
            return prompt
"""

I1_SELF_IN_BRANCH = """
import sys


class LocalRunner:
    if sys.platform == "win32":

        def load(self, model_dir: str) -> None:
            self.WORD = 0
"""

I1_FOR_SELF = """
class LocalRunner:
    def __init__(self) -> None:
        self.attempt = 0

    def run(self, values: list[int]) -> None:
        for self.WORD in values:
            pass
"""

I1_WITH_SELF = """
import contextlib


class LocalRunner:
    def open(self, path: str) -> None:
        with contextlib.nullcontext(path) as self.WORD:
            pass
"""

# BODY becomes a statement in the body of ExtractOptions (fail) or nothing (pass).
I2_OPTIONS = """
import sys
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    DOCdoc_type_hint: str | None
    max_long_edge: int
BODY"""

I2_BRANCH = """    if sys.platform == "win32":
        mlx_cache: str = ""
"""

I2_METHOD = """
    def scaled(self) -> int:
        return self.max_long_edge
"""

# DECO and FIRST: the decorator and the first parameter of a method extract that the
# runtime layer does not reach.
CODEX2 = """
import sys

from PKG.extract.types import ExtractOptions, Failure

sm = staticmethod

if sys.platform == "win32":

    class LocalExtractor:
        DECO
        def extract(FIRSTpages: list[bytes], opts: ExtractOptions) -> Failure:
            return Failure(str(len(pages)))
"""

CODEX3_ADAPTER = """
from dataclasses import dataclass

from PKG.extract.opts import ExtractOptions


@dataclass
class Request:
    pages: list[bytes]
    opts: ExtractOptions

    def __init__(self, pages: str, opts: int) -> None:
        self.pages = [pages.encode()]


def build(pages: list[bytes], opts: ExtractOptions) -> int:
    return len(pages)
"""

CODEX3_CLASS_STATEMENT = """
import sys

if sys.platform == "win32":

    class NAME:
        def __init__(self, pages: list[bytes], opts: object, ref: int) -> None:
            self.ref = ref
"""

CODEX3_CLASS_ATTRIBUTE = """
from PKG.adapter import Request, build


class LocalExtractor:
    extract = VALUE
"""

CODEX4_OPTIONS = """
import dataclasses

ExtractOptions = dataclasses.make_dataclass(
    "ExtractOptions",
    [("doc_type_hint", str | None), ("max_long_edge", int)],
    namespace={"__slots__": ("doc_type_hint", "max_long_edge"EXTRA)},
    frozen=True,
)
"""

CODEX12 = """
from PKG.extract.opts import ExtractOptions

OPTS = ExtractOptions(None, 2296)


def extract(pages: list[bytes], KINDopts: ExtractOptionsDEFAULT) -> int:
    return len(pages)
"""

M10_OUTSIDE = """
def extract(condition: object, arr: object) -> object:
    return arr
"""


def _word(text: str, *, bad: bool) -> str:
    return text.replace("WORD", "document_id" if bad else "revision")


def _i2(body: str, *, docstring: bool = False) -> str:
    doc = '"""Options for one extraction."""\n    ' if docstring else ""
    return I2_OPTIONS.replace("BODY", body).replace("DOC", doc)


def _codex2(deco: str, first: str) -> str:
    return CODEX2.replace("DECO", deco).replace("FIRST", first)


def _codex12(*, kind: str = "", default: str = "") -> str:
    return CODEX12.replace("KIND", kind).replace("DEFAULT", default)


FAIL_ROUND7: dict[str, dict[str, str]] = {
    # Codex 1: a module file shadows the package folder, which has no __init__.py;
    # its wide extract is reached by neither layer. Two causes at once, so its twins
    # are those of the two halves below.
    "R-codex1-root-shadowed": {
        NO_EXTRACT_INIT: "",
        "extract.py": "",
        "extract/local.py": CODEX1_WIDE_LOCAL,
    },
    # Codex 1, half 1: a file next to the package folder (twin: R-package-alone)
    "R-codex1-file-next-to-package": {
        "extract.py": "",
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": R1_LOCAL_OK,
    },
    # Codex 1, half 2: the package folder without __init__.py (twin: R-package-with-init)
    "R-codex1-folder-without-init": {
        NO_EXTRACT_INIT: "",
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": R1_LOCAL_OK,
    },
    # Codex 8: a file and a package of the same name; the package imports sqlite3
    # (Codex's reproduction), and the same with a pure package (twin: R-codex8-package-alone)
    "R-codex8-file-and-package": {
        "backend.py": "",
        "backend/__init__.py": "import sqlite3\n",
        "extract/use.py": "import PKG.backend\n",
    },
    "R-codex8-file-and-pure-package": {
        "backend.py": "",
        "backend/__init__.py": "SCALE = 2\n",
        "extract/use.py": "import PKG.backend\n",
    },
    # Codex 9: from-import of a folder without __init__.py (twin: R-codex9-package-import;
    # the import closure's message is in test_round7_codex9_closure_message)
    "R-codex9-namespace-import": {
        "extract/backends/local.py": CODEX9_HELPER,
        "extract/use.py": CODEX9_USE,
    },
    # R: a module file name under the package that is not an identifier, though the
    # walk reaches it (twin: A-named-file)
    "R-file-not-identifier": {"extract/opts.py": OPTIONS_OK, "extract/local-v2.py": R1_LOCAL_OK},
    # R: a folder name under the package that is not an identifier (twin: A-with-init-correct)
    "R-folder-not-identifier": {
        "extract/opts.py": OPTIONS_OK,
        "extract/v1.0/__init__.py": "",
        "extract/v1.0/local.py": R1_LOCAL_OK,
    },
    # Sub I1: identity words under a branch the runtime layer does not take (twins:
    # the same names with "_ok")
    "E3-branch-function": {"extract/local.py": _word(I1_FUNCTION, bad=True)},
    "E3-try-else-function": {"extract/local.py": _word(I1_TRY_ELSE, bad=True)},
    "E3-branch-field": {"extract/local.py": _word(I1_FIELD, bad=True)},
    "E3-branch-method-param": {"extract/local.py": _word(I1_METHOD_PARAM, bad=True)},
    "E3-branch-self-target": {"extract/local.py": _word(I1_SELF_IN_BRANCH, bad=True)},
    "E3-for-self-target": {"extract/local.py": _word(I1_FOR_SELF, bad=True)},
    "E3-with-self-target": {"extract/local.py": _word(I1_WITH_SELF, bad=True)},
    # Sub I2: a third field under a branch in ExtractOptions, and a method there
    # (twin of both: E2-body-fields)
    "E2-body-branch": {"extract/opts.py": _i2(I2_BRANCH)},
    "E2-body-method": {"extract/opts.py": _i2(I2_METHOD)},
    # Codex 2: an aliased staticmethod, wide (Codex's reproduction; twin:
    # codex2-alias-receiver-self) and with the right two parameters (twin:
    # codex2-bare-staticmethod)
    "codex2-alias-wide": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _codex2("@sm", "extra, "),
    },
    "codex2-alias-two": {"extract/types.py": TYPES_OK, "extract/local.py": _codex2("@sm", "")},
    # Codex 3: a class under the name extract, as a module attribute (twin:
    # codex3-function) and as a class attribute (twin: codex3-class-attribute-function)
    "codex3-module-attribute": {
        "adapter.py": CODEX3_ADAPTER,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "from PKG.adapter import Request as extract\n",
    },
    "codex3-class-attribute": {
        "adapter.py": CODEX3_ADAPTER,
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": CODEX3_CLASS_ATTRIBUTE.replace("VALUE", "Request"),
    },
    # Codex 3 in the source: a class statement named extract under a false branch
    # (twin: codex3-class-statement-other-name)
    "codex3-class-statement": {
        "extract/local.py": CODEX3_CLASS_STATEMENT.replace("NAME", "extract"),
    },
    # Codex 4: __slots__ written by hand with __dict__ (twin: codex4-exact-slots)
    "codex4-slots-with-dict": {
        "extract/opts.py": CODEX4_OPTIONS.replace("EXTRA", ', "__dict__"'),
        "extract/local.py": R1_LOCAL_OK,
    },
    # Codex 12: the right names, the wrong kind (twin: codex12-plain)
    "codex12-keyword-only": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": _codex12(kind="*, "),
    },
    "codex12-default": {
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": _codex12(default=" = OPTS"),
    },
    # Sub M10: a function extract from outside the application (twin: M10-module-import)
    "M10-outside-function": {
        "OUTSIDE": M10_OUTSIDE,
        "extract/__init__.py": "from PKG_outside import extract as extract\n",
    },
}

NOT_A_CLASS = "extract must be a function or method, not a class"
RECEIVER = "a method's first parameter is self or cls; for a static method write @staticmethod"
IDENTITY = "'document_id' contains identity words ['document']"

EXPECTED_ROUND7: dict[str, list[str]] = {
    "R-codex1-root-shadowed": [
        _no_init("extract"),
        "/extract.py and the folder ",
        "/extract/ have the same module name: rename or remove ",
        "local.py: not reached by the import walk (module ",
    ],
    "R-codex1-file-next-to-package": [
        "/extract.py and the folder ",
        "/extract/ have the same module name: rename or remove ",
    ],
    "R-codex1-folder-without-init": [_no_init("extract")],
    "R-codex8-file-and-package": [
        "/backend.py and the folder ",
        "/backend/ have the same module name: rename or remove ",
    ],
    "R-codex8-file-and-pure-package": [
        "/backend.py and the folder ",
        "/backend/ have the same module name: rename or remove ",
    ],
    "R-codex9-namespace-import": [_no_init("extract/backends")],
    "R-file-not-identifier": ["/extract/local-v2.py:0: 'local-v2' is not an identifier: rename"],
    "R-folder-not-identifier": ["/extract/v1.0/local.py:0: 'v1.0' is not an identifier: rename"],
    "E3-branch-function": [f"local.py:6: load_runner: {IDENTITY}"],
    "E3-try-else-function": [f"local.py:8: load_runner: {IDENTITY}"],
    "E3-branch-field": [
        "local.py:10: RunnerConfig field: 'document_id' contains identity words ['document']"
    ],
    "E3-branch-method-param": [f"local.py:8: LocalRunner.generate: {IDENTITY}"],
    "E3-branch-self-target": [f"local.py:9: LocalRunner: self.document_id: {IDENTITY}"],
    "E3-for-self-target": [f"local.py:7: LocalRunner: self.document_id: {IDENTITY}"],
    "E3-with-self-target": [f"local.py:7: LocalRunner: self.document_id: {IDENTITY}"],
    "E2-body-branch": [
        "opts.py:10: ExtractOptions body may hold only a docstring and annotated fields"
        " (name: T or name: T = value), found If: move it out of the class"
    ],
    "E2-body-method": [
        "opts.py:11: ExtractOptions body may hold only a docstring and annotated fields"
        " (name: T or name: T = value), found FunctionDef: move it out of the class"
    ],
    "codex2-alias-wide": [f"local.py:12: LocalExtractor.extract (source): {RECEIVER}"],
    "codex2-alias-two": [f"local.py:12: LocalExtractor.extract (source): {RECEIVER}"],
    "codex3-module-attribute": [f"extract:0: extract: {NOT_A_CLASS}"],
    "codex3-class-attribute": [f"local:0: LocalExtractor.extract: {NOT_A_CLASS}"],
    "codex3-class-statement": [f"local.py:6: extract (source): {NOT_A_CLASS}"],
    "codex4-slots-with-dict": [
        "ExtractOptions.__slots__ must be exactly ['doc_type_hint', 'max_long_edge'], got"
        " ['doc_type_hint', 'max_long_edge', '__dict__']: use dataclass(frozen=True,"
        " slots=True) and do not write __slots__ by hand"
    ],
    "codex12-keyword-only": [
        f"local:0: extract: {SIG} ('pages', 'opts'); opts is keyword-only",
        f"extract (source): {SIG} ('pages', 'opts'); opts is keyword-only",
    ],
    "codex12-default": [
        f"local:0: extract: {SIG} ('pages', 'opts'); opts has a default",
        f"extract (source): {SIG} ('pages', 'opts'); opts has a default",
    ],
    "M10-outside-function": [
        f"extract:0: extract: {SIG} ('condition', 'arr')",
        f"_outside.extract {OUTSIDE_CLASS_HINT}",
    ],
}

PASS_ROUND7: dict[str, dict[str, str]] = {
    # R: twins of the Codex 1 halves
    "R-package-alone": {"extract/opts.py": OPTIONS_OK, "extract/local.py": R1_LOCAL_OK},
    "R-package-with-init": {
        "extract/__init__.py": "",
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": R1_LOCAL_OK,
    },
    "R-codex8-package-alone": {
        "backend/__init__.py": "SCALE = 2\n",
        "extract/use.py": "import PKG.backend\n",
    },
    "R-codex9-package-import": {
        "extract/backends/__init__.py": "",
        "extract/backends/local.py": CODEX9_HELPER,
        "extract/use.py": CODEX9_USE,
    },
    "E3-branch-function-ok": {"extract/local.py": _word(I1_FUNCTION, bad=False)},
    "E3-try-else-function-ok": {"extract/local.py": _word(I1_TRY_ELSE, bad=False)},
    "E3-branch-field-ok": {"extract/local.py": _word(I1_FIELD, bad=False)},
    "E3-branch-method-param-ok": {"extract/local.py": _word(I1_METHOD_PARAM, bad=False)},
    "E3-branch-self-target-ok": {"extract/local.py": _word(I1_SELF_IN_BRANCH, bad=False)},
    "E3-for-self-target-ok": {"extract/local.py": _word(I1_FOR_SELF, bad=False)},
    "E3-with-self-target-ok": {"extract/local.py": _word(I1_WITH_SELF, bad=False)},
    "E2-body-fields": {"extract/opts.py": _i2("")},
    "E2-body-docstring": {"extract/opts.py": _i2("", docstring=True)},
    "codex2-bare-staticmethod": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _codex2("@staticmethod", ""),
    },
    # The boundary of the receiver rule: the source layer reads the receiver's name,
    # not what an aliased decorator does (docs/CHECKS.md, "What this check does not see")
    "codex2-alias-receiver-self": {
        "extract/types.py": TYPES_OK,
        "extract/local.py": _codex2("@sm", "self, "),
    },
    "codex3-function": {
        "adapter.py": CODEX3_ADAPTER,
        "extract/opts.py": OPTIONS_OK,
        "extract/__init__.py": "from PKG.adapter import build as extract\n",
    },
    "codex3-class-attribute-function": {
        "adapter.py": CODEX3_ADAPTER,
        "extract/opts.py": OPTIONS_OK,
        "extract/local.py": CODEX3_CLASS_ATTRIBUTE.replace("VALUE", "staticmethod(build)"),
    },
    "codex3-class-statement-other-name": {
        "extract/local.py": CODEX3_CLASS_STATEMENT.replace("NAME", "Request"),
    },
    "codex4-exact-slots": {
        "extract/opts.py": CODEX4_OPTIONS.replace("EXTRA", ""),
        "extract/local.py": R1_LOCAL_OK,
    },
    "codex12-plain": {"extract/opts.py": OPTIONS_OK, "extract/local.py": _codex12()},
    "M10-module-import": {
        "OUTSIDE": M10_OUTSIDE,
        "extract/__init__.py": "import PKG_outside\n",
    },
}


def install_case(root: Path, modules: dict[str, str]) -> str:
    """``install_with_outside``, and without the extract folder's __init__.py when
    the case holds ``NO_EXTRACT_INIT``."""
    files = {k: v for k, v in modules.items() if k not in {"OUTSIDE", NO_EXTRACT_INIT}}
    name = install(root, files, extract_init=NO_EXTRACT_INIT not in modules)
    if "OUTSIDE" in modules:
        text = textwrap.dedent(modules["OUTSIDE"]).replace("PKG", name)
        (root / f"{name}_outside.py").write_text(text, encoding="utf-8")
    return name


@pytest.mark.parametrize("case", sorted(FAIL_ROUND7))
def test_round7_violations_fail(plant: Path, case: str) -> None:
    name = install_case(plant, FAIL_ROUND7[case])
    joined = "\n".join(run_all(plant, name))
    missing = [e for e in EXPECTED_ROUND7[case] if e not in joined]
    assert missing == [], joined


@pytest.mark.parametrize("case", sorted(PASS_ROUND7))
def test_round7_twins_pass(plant: Path, case: str) -> None:
    name = install_case(plant, PASS_ROUND7[case])
    assert run_all(plant, name) == []


def test_round7_placement_on_file_lists() -> None:
    """R on file lists alone: every folder on the way to a Python file under the
    application folder needs __init__.py (not only the file's own folder), and a
    folder that holds no Python file needs none."""
    files = [
        "mda/__init__.py",
        "mda/extract/__init__.py",
        "mda/extract/a/b/__init__.py",
        "mda/extract/a/b/local.py",
        "mda/templates/page.html",
    ]
    found = [str(v) for v in es.check_placement(files)]
    assert found == [
        "mda/extract/a:0: a folder under mda/ that holds Python files has no __init__.py:"
        " add mda/extract/a/__init__.py (the import walk does not enter a folder without it)"
    ]
    assert es.check_placement([*files, "mda/extract/a/__init__.py"]) == []


def test_round7_codex9_closure_message(tmp_path: Path) -> None:
    """Codex 9 in the application's own tree: the import closure does not follow a
    folder without __init__.py, and its message says to look for one; with
    __init__.py the same import passes. (A planted package outside mda and
    mdcontract is not an internal root, so this is not in FAIL_ROUND7.)"""
    files = {
        "mda/__init__.py": "",
        "mda/extract/__init__.py": "",
        "mda/extract/backends/local.py": CODEX9_HELPER,
        "mda/extract/use.py": CODEX9_USE.replace("PKG", "mda"),
    }
    _tree(tmp_path, files)
    found = [str(v) for v in es.check_closure(tmp_path)]
    assert any(
        "cannot find repository module mda.extract.backends (import chain: " in m
        and "check whether it is a folder without __init__.py (add one)" in m
        for m in found
    ), found
    _tree(tmp_path, {"mda/extract/backends/__init__.py": ""})
    assert es.check_closure(tmp_path) == []


# --- round 8: every name a class body binds -------------------------------------------
# Codex R6: a class-body loop target (for filename in ...) stays a class attribute. The
# source layer read only assignments, so under a branch false on macOS and Linux it
# found nothing, while the runtime layer caught it wherever the branch is true. Each
# form below sits in a class body under sys.platform == "win32"; WORD becomes an
# identity word (fail, in the source layer) or a neutral name (the twin, passes).

CLASS_BINDING = """
import contextlib
import sys


class ReplayCatalog:
    names: list[str] = []
    if CONDITION:
BODY"""

WIN32 = 'sys.platform == "win32"'

# form: (body under the branch, line of the binding, identity word, neutral twin)
BINDING_FORMS: dict[str, tuple[str, int, str, str]] = {
    "for": ("for WORD in ('sample.json',):\n    names.append(WORD)", 9, "filename", "label"),
    "for-tuple": (
        "for (label, WORD) in (('a', 'sample.json'),):\n    names.append(WORD)",
        9,
        "filename",
        "sample_name",
    ),
    "with-as": (
        "with contextlib.nullcontext('sample.json') as WORD:\n    names.append(WORD)",
        9,
        "filename",
        "label",
    ),
    "import-as": ("import json as WORD", 9, "filename", "json_module"),
    "except-as": (
        "try:\n    names.append('sample.json')\n"
        "except Exception as WORD:\n    names.append(str(WORD))",
        11,
        "filename",
        "exc",
    ),
    "match-mapping": (
        "match {'k': 'sample.json'}:\n    case {'k': WORD}:\n        names.append(WORD)",
        10,
        "filename",
        "label",
    ),
    # beyond the six the adjudication names: the other forms the probe showed
    "from-import": ("from os.path import WORD", 9, "basename", "dirname"),
    "augmented": ("WORD += '.json'", 9, "filename", "label"),
    "walrus": ("names.append(WORD := 'sample.json')", 9, "filename", "label"),
    "match-as": (
        "match 'sample.json':\n    case str() as WORD:\n        names.append(WORD)",
        10,
        "filename",
        "label",
    ),
    "match-star": (
        "match ['sample.json']:\n    case [*WORD]:\n        names.extend(WORD)",
        10,
        "filename",
        "labels",
    ),
    "match-rest": (
        "match {'k': 'sample.json'}:\n    case {**WORD}:\n        names.extend(WORD)",
        10,
        "filename",
        "labels",
    ),
    "type-alias": ("type WORD = str", 9, "filename", "Label"),
    "walrus-in-default": (
        "def first(self, limit: int = (WORD := 1)) -> int:\n    return limit",
        9,
        "filename",
        "label",
    ),
    # R9 (sub R8 m1): := where it runs in the class scope around a nested def or
    # class (a decorator, a parameter or return annotation, a base), and a capture in
    # a match class pattern
    "walrus-in-decorator": (
        "@(WORD := staticmethod)\ndef first() -> int:\n    return 0",
        9,
        "filename",
        "label",
    ),
    "walrus-in-annotation": (
        "def first(self, limit: (WORD := int)) -> int:\n    return 0",
        9,
        "filename",
        "label",
    ),
    "walrus-in-return-annotation": (
        "def first(self) -> (WORD := int):\n    return 0",
        9,
        "filename",
        "label",
    ),
    "walrus-in-base": ("class Inner((WORD := object)):\n    pass", 9, "filename", "label"),
    "match-class": (
        "match 'sample.json':\n    case str(WORD):\n        names.append(WORD)",
        10,
        "filename",
        "label",
    ),
}


def _binding(form: str, *, bad: bool, condition: str = WIN32) -> str:
    body, _line, word, neutral = BINDING_FORMS[form]
    text = textwrap.indent(body.replace("WORD", word if bad else neutral), " " * 8)
    return CLASS_BINDING.replace("CONDITION", condition).replace("BODY", text + "\n")


def _binding_message(form: str) -> str:
    _body, line, word, _neutral = BINDING_FORMS[form]
    return f"catalog.py:{line}: ReplayCatalog field: {word!r} contains identity words [{word!r}]"


@pytest.mark.parametrize("form", sorted(BINDING_FORMS))
def test_round8_class_body_bindings_fail(plant: Path, form: str) -> None:
    name = install(plant, {"extract/catalog.py": _binding(form, bad=True)})
    joined = "\n".join(run_all(plant, name))
    assert f"/extract/{_binding_message(form)}" in joined, joined


@pytest.mark.parametrize("form", sorted(BINDING_FORMS))
def test_round8_class_body_bindings_twins_pass(plant: Path, form: str) -> None:
    name = install(plant, {"extract/catalog.py": _binding(form, bad=False)})
    assert run_all(plant, name) == []


@pytest.mark.parametrize("condition", [WIN32, 'sys.platform != "win32"'])
def test_round8_class_for_source_layer_either_branch(condition: str) -> None:
    """Codex R6's reproduction on the source layer alone: the same diagnostic
    whether the branch is false or true where the check runs."""
    source = textwrap.dedent(_binding("for", bad=True, condition=condition))
    found = [str(v) for v in es.check_source(source, "catalog.py")]
    assert found == [_binding_message("for")]


# Where names are not the class body's own: a method's local, a comprehension's
# target and a lambda's parameter in the class body pass.
PASS_ROUND8_SCOPES: dict[str, str] = {
    "method-local": """
class ReplayCatalog:
    def load(self, names: list[str]) -> list[str]:
        for filename in names:
            names.append(filename)
        return names
""",
    "comprehension-target": """
class ReplayCatalog:
    names = [filename.upper() for filename in ("sample.json",)]
""",
    "lambda-parameter": """
class ReplayCatalog:
    names = sorted(("b.json", "a.json"), key=lambda filename: filename)
""",
    # R9 (sub R8 m1): := in a lambda's body binds in the lambda, not the class
    "lambda-body-walrus": """
class ReplayCatalog:
    key = lambda: (filename := 1)
""",
}


@pytest.mark.parametrize("case", sorted(PASS_ROUND8_SCOPES))
def test_round8_names_in_inner_scopes_pass(plant: Path, case: str) -> None:
    name = install(plant, {"extract/catalog.py": PASS_ROUND8_SCOPES[case]})
    assert run_all(plant, name) == []


# Sub R7 m2: a string right after a field (an attribute docstring) in ExtractOptions
# passes; another expression there stays a violation.
OPTIONS_ATTRIBUTE_DOCSTRINGS = """
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    \"\"\"Options for one extraction.\"\"\"

    doc_type_hint: str | None
    \"\"\"The document type the caller expects, if any.\"\"\"
    max_long_edge: int
    \"\"\"The longest edge of a page image, in pixels.\"\"\"
"""

OPTIONS_AFTER_FIELD = """
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    doc_type_hint: str | None
    EXPRESSION
    max_long_edge: int
"""

BODY_RULE = (
    "ExtractOptions body may hold only a docstring and annotated fields"
    " (name: T or name: T = value), found Expr: move it out of the class"
)


def test_round8_options_attribute_docstrings_pass(plant: Path) -> None:
    name = install(plant, {"extract/opts.py": OPTIONS_ATTRIBUTE_DOCSTRINGS})
    assert run_all(plant, name) == []


@pytest.mark.parametrize("expression", ['len("doc_type_hint")', 'f"{len(__name__)}"'])
def test_round8_options_other_expression_after_field_fails(plant: Path, expression: str) -> None:
    source = OPTIONS_AFTER_FIELD.replace("EXPRESSION", expression)
    name = install(plant, {"extract/opts.py": source})
    joined = "\n".join(run_all(plant, name))
    assert f"/extract/opts.py:8: {BODY_RULE}" in joined, joined


# --- round 8, continued: a def under a decorator that leaves a field -----------------
# At runtime a def under functools.cached_property (and the other FIELD_DECORATORS)
# is a non-callable value in the class __dict__, so a field; the source layer did not
# read def names. Under a branch false on macOS and Linux it found nothing. The rule
# reads the name of a def (or class) whose decorator's last identifier is in
# FIELD_DECORATORS, and only those: a def the runtime layer does not read as a field
# stays unread (the passing cases below run at the top of the class body too), and a
# decorator outside the set is not read even where the runtime layer reads its result.

DECORATED_IN_CLASS = """
import abc
import contextlib
import functools
import sys
import types
from functools import cached_property


def member(fn: object) -> object:
    return fn


class ReplayCatalog(abc.ABC):
    names: list[str] = []
BODY"""

BRANCH_TRUE = 'sys.platform != "win32"'
IN_BRANCH_LINE = 18  # the line of the decorated statement under the branch
AT_TOP_LINE = 17  # the same at the top of the class body

# form: a decorated statement whose name is WORD (identity word, or "label" for the twin)
DECORATED_FORMS: dict[str, str] = {
    "functools-cached-property": (
        "@functools.cached_property\ndef WORD(self) -> str:\n    return ''"
    ),
    "bare-cached-property": "@cached_property\ndef WORD(self) -> str:\n    return ''",
    "async-cached-property": (
        "@functools.cached_property\nasync def WORD(self) -> str:\n    return ''"
    ),
    "singledispatchmethod": (
        "@functools.singledispatchmethod\ndef WORD(self, arg: object) -> str:\n    return ''"
    ),
    "dynamic-class-attribute": (
        "@types.DynamicClassAttribute\ndef WORD(self) -> str:\n    return ''"
    ),
    "class-cached-property": "@functools.cached_property\nclass WORD:\n    pass",
    # R9 (Codex R8): the name anywhere in the decorator expression. Of the four, only
    # functools.cached_property takes a subscript (measured); the other name is shown
    # in a conditional expression
    "subscript-cached-property": "@cached_property[str]\ndef WORD(self) -> str:\n    return ''",
    "subscript-functools-cached-property": (
        "@functools.cached_property[str]\ndef WORD(self) -> str:\n    return ''"
    ),
    "conditional-dynamic-class-attribute": (
        "@(types.DynamicClassAttribute if sys.version_info >= (3, 12) else property)\n"
        "def WORD(self) -> str:\n    return ''"
    ),
}

# a def whose name holds an identity word and which no layer reads as a field
UNREAD_DEFS: dict[str, str] = {
    "property": "@property\ndef filename(self) -> str:\n    return ''",
    "abstractmethod": "@abc.abstractmethod\ndef load_document(self) -> str:\n    return ''",
    "lru-cache": "@functools.lru_cache\ndef filename(self) -> str:\n    return ''",
    "lru-cache-called": (
        "@functools.lru_cache(maxsize=None)\ndef filename(self) -> str:\n    return ''"
    ),
    "staticmethod": "@staticmethod\ndef filename() -> str:\n    return ''",
    "classmethod": "@classmethod\ndef filename(cls) -> str:\n    return ''",
    "no-decorator": "def filename(self) -> str:\n    return ''",
    # a local decorator whose name is that of an enum one (member returns fn here)
    "local-member": "@member\ndef load_document(self) -> str:\n    return ''",
    # R9: a called decorator outside the set
    "lru-cache-called-document": (
        "@functools.lru_cache(maxsize=None)\ndef load_document(self) -> str:\n    return ''"
    ),
}

# a decorator outside FIELD_DECORATORS whose result the runtime layer reads as a field
# at the top of the body: the source layer does not read it (docs/CHECKS.md, "What
# this check does not see")
OUTSIDE_SET_DEFS: dict[str, str] = {
    "contextlib-suppress": "@contextlib.suppress\ndef load_document(self) -> str:\n    return ''",
}

# every name in FIELD_DECORATORS, spelled as the module that was measured has it
FIELD_DECORATOR_SOURCES: dict[str, str] = {
    "DynamicClassAttribute": "types.DynamicClassAttribute",
    "cached_property": "functools.cached_property",
    "classproperty": "django.utils.functional.classproperty",
    "singledispatchmethod": "functools.singledispatchmethod",
}


def _decorated(statement: str, *, condition: str | None = WIN32) -> str:
    """The statement at the top of the class body, or under ``if condition:``."""
    if condition is None:
        body = textwrap.indent(statement, " " * 4)
    else:
        body = f"    if {condition}:\n" + textwrap.indent(statement, " " * 8)
    return DECORATED_IN_CLASS.replace("BODY", body + "\n")


def _field_message(line: int, word: str = "filename") -> str:
    return f"catalog.py:{line}: ReplayCatalog field: {word!r} contains identity words [{word!r}]"


@pytest.mark.parametrize("form", sorted(DECORATED_FORMS))
def test_round8_field_decorated_def_fails(plant: Path, form: str) -> None:
    source = _decorated(DECORATED_FORMS[form].replace("WORD", "filename"))
    name = install(plant, {"extract/catalog.py": source})
    joined = "\n".join(run_all(plant, name))
    assert f"/extract/{_field_message(IN_BRANCH_LINE)}" in joined, joined


@pytest.mark.parametrize("form", sorted(DECORATED_FORMS))
def test_round8_field_decorated_def_twins_pass(plant: Path, form: str) -> None:
    source = _decorated(DECORATED_FORMS[form].replace("WORD", "label"))
    name = install(plant, {"extract/catalog.py": source})
    assert run_all(plant, name) == []


@pytest.mark.parametrize("condition", [WIN32, BRANCH_TRUE])
def test_round8_cached_property_source_layer_either_branch(condition: str) -> None:
    statement = DECORATED_FORMS["functools-cached-property"].replace("WORD", "filename")
    source = textwrap.dedent(_decorated(statement, condition=condition))
    found = [str(v) for v in es.check_source(source, "catalog.py")]
    assert found == [_field_message(IN_BRANCH_LINE)]


@pytest.mark.parametrize("placement", ["top", "false-branch"])
@pytest.mark.parametrize("case", sorted(UNREAD_DEFS))
def test_round8_unread_defs_pass(plant: Path, case: str, placement: str) -> None:
    condition = None if placement == "top" else WIN32
    source = _decorated(UNREAD_DEFS[case], condition=condition)
    name = install(plant, {"extract/catalog.py": source})
    assert run_all(plant, name) == []


@pytest.mark.parametrize("placement", ["top", "false-branch"])
@pytest.mark.parametrize("case", sorted(OUTSIDE_SET_DEFS))
def test_round8_decorators_outside_the_set_not_read_in_source(case: str, placement: str) -> None:
    condition = None if placement == "top" else WIN32
    source = textwrap.dedent(_decorated(OUTSIDE_SET_DEFS[case], condition=condition))
    assert es.check_source(source, "catalog.py") == []


def test_round8_field_decorators_match_the_measured_names() -> None:
    assert set(FIELD_DECORATOR_SOURCES) == es.FIELD_DECORATORS


@pytest.mark.parametrize("last", sorted(FIELD_DECORATOR_SOURCES))
def test_round8_field_decorators_are_runtime_fields(plant: Path, last: str) -> None:
    """The invariant: the source layer reads a decorated def as a field only where
    the runtime layer does. Each name of FIELD_DECORATORS, at the top of the class
    body, is reported by both layers."""
    qualified = FIELD_DECORATOR_SOURCES[last]
    module = qualified.rsplit(".", 1)[0]
    statement = f"@{qualified}\ndef filename(self) -> str:\n    return ''"
    source = f"import {module}" + _decorated(statement, condition=None)  # on the blank line 1
    name = install(plant, {"extract/catalog.py": source})
    joined = "\n".join(run_all(plant, name))
    runtime = ".extract.catalog:0: ReplayCatalog field: 'filename' contains identity words"
    assert f"/extract/{_field_message(AT_TOP_LINE)}" in joined, joined
    assert runtime in joined, joined


# --- round 9: a field decorator anywhere in the decorator expression -----------------
# Codex R8: @cached_property[str] is a working decorator whose result the runtime layer
# reads as a field; the source layer matched only a bare name or a dotted one, so under
# a branch false on macOS and Linux it found nothing. The subscript forms (and the
# conditional expression) are in DECORATED_FORMS; here the same source diagnostic with
# the branch false and true.


@pytest.mark.parametrize("condition", [WIN32, BRANCH_TRUE])
@pytest.mark.parametrize(
    "form", ["subscript-cached-property", "subscript-functools-cached-property"]
)
def test_round9_subscript_decorator_source_layer_either_branch(form: str, condition: str) -> None:
    statement = DECORATED_FORMS[form].replace("WORD", "filename")
    source = textwrap.dedent(_decorated(statement, condition=condition))
    found = [str(v) for v in es.check_source(source, "catalog.py")]
    assert found == [_field_message(IN_BRANCH_LINE)]
