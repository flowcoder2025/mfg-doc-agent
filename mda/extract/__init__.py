"""Extractors: page images in, extraction result out.

Contract (plan 5.1): ``Extractor.extract(pages: list[bytes], opts: ExtractOptions)
-> ExtractOutcome``. An extractor receives the page image bytes and the options
only: no file names, paths, document IDs or database connections.
``tools/repo_rules/extract_surface.py`` checks the parts of this that can be
decided without running a job (the signature, the shape of ``ExtractOptions``,
identity words in names, imports); the job tests (T-JOB 6) check what actually
arrives.

The extractors are ``local`` (a model on this machine; ``mda/extract/local.py`` with the
MLX runner ``mda/extract/runner_mlx.py``, docs/local.md), ``external`` (a provider's
model; ``mda/extract/external.py`` with the Anthropic layer
``mda/extract/provider_anthropic.py``, docs/EXTERNAL.md), ``replay`` (stored real
responses, looked up by the hash of the page images; ``mda/extract/replay.py``) and
``fake`` (test outcomes chosen in advance; ``mda/extract/fake.py``). Every extractor that
receives model text turns it into a result with ``mda.extract.finish`` (shape check,
semantic check, line ids).
"""

from dataclasses import dataclass
from typing import Protocol

from mdcontract.enums import DocType, FailureKind
from mdcontract.extraction import ExtractionResult


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    """What an extractor may know besides the page images (plan 5.1)."""

    doc_type_hint: DocType | None
    """The document kind a person chose before a re-read, or ``None``."""
    max_long_edge: int
    """Longest image edge, in pixels, the extractor may send to its model."""


@dataclass(frozen=True, slots=True)
class ProviderMeta:
    """Where a model call went: provider address, model id, request id."""

    provider_host: str
    model_id: str
    request_id: str | None


@dataclass(frozen=True, slots=True)
class Success:
    """A read that produced a checked extraction result.

    ``raw_response`` is the provider's original response, stored to a file
    before the result is saved. ``usage`` holds token counts.
    """

    result: ExtractionResult
    raw_response: bytes
    usage: dict[str, int] | None
    provider_meta: ProviderMeta | None


@dataclass(frozen=True, slots=True)
class Failure:
    """A read that failed. ``kind`` is one of the contract's failure kinds.

    ``raw_response`` is kept when the provider answered (a refusal, a truncated or
    malformed response) so that it is stored, not dropped. ``usage`` and
    ``provider_meta`` are filled when the provider reported them.
    """

    kind: FailureKind
    detail: str
    raw_response: bytes | None
    usage: dict[str, int] | None = None
    provider_meta: ProviderMeta | None = None


ExtractOutcome = Success | Failure


class Extractor(Protocol):
    """Reads one document's page images. Configuration goes to the constructor."""

    def extract(self, pages: list[bytes], opts: ExtractOptions) -> ExtractOutcome: ...
