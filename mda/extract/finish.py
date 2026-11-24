"""The post-processing every extractor applies to the text a model returned.

``parse_model_output`` is the one place where model text becomes an
``ExtractionResult`` (plan 5.1, K23):

1. ``json.loads``: the text must be one JSON value (a decoder limit, such as the
   integer digit limit or the nesting depth, counts as malformed);
2. ``ModelExtraction.model_validate``: the shape the model returns;
3. ``to_stored``: line ids from page and order (a line page below 1 fails here);
4. ``semantic_errors(result, page_count)``: the four semantic checks.

Any failure is ``MalformedOutput``; ``outcome_from_model_output`` turns it, and
any other exception raised while checking, into a ``malformed`` failure that keeps
the raw response, usage and provider metadata. The replay extractor uses this
now; the external (WI-008) and local (WI-017A) extractors use the same functions.
"""

import json

from mdcontract.enums import FailureKind
from mdcontract.extraction import ExtractionResult, ModelExtraction, to_stored
from mdcontract.semantic import semantic_errors
from pydantic import ValidationError

from mda.extract import ExtractOutcome, Failure, ProviderMeta, Success

# How many individual problems a failure detail lists before it only counts them.
DETAIL_ITEMS = 5


class MalformedOutput(ValueError):
    """The model's text is not a valid extraction result for these pages."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _listed(items: list[str]) -> str:
    shown = "; ".join(items[:DETAIL_ITEMS])
    rest = len(items) - DETAIL_ITEMS
    return f"{shown}; and {rest} more" if rest > 0 else shown


def parse_model_output(text: str, page_count: int) -> ExtractionResult:
    """The checked, stored-shape result for ``text``, or ``MalformedOutput``."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as error:
        # ValueError covers JSONDecodeError and the integer digit limit.
        raise MalformedOutput(f"not JSON: {type(error).__name__}: {error}") from error
    try:
        model = ModelExtraction.model_validate(data)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']) or '(root)'}: {item['msg']}"
            for item in error.errors()
        ]
        raise MalformedOutput(
            f"shape check: {len(problems)} error(s): {_listed(problems)}"
        ) from error
    try:
        result = to_stored(model)
    except ValueError as error:
        raise MalformedOutput(f"line ids: {error}") from error
    found = semantic_errors(result, page_count)
    if found:
        raise MalformedOutput(f"semantic check: {_listed([str(e) for e in found])}")
    return result


def outcome_from_model_output(
    text: str,
    page_count: int,
    raw_response: bytes,
    usage: dict[str, int] | None,
    provider_meta: ProviderMeta | None,
) -> ExtractOutcome:
    """``Success`` with the checked result, or a ``malformed`` ``Failure``."""
    try:
        result = parse_model_output(text, page_count)
    except MalformedOutput as error:
        return Failure(FailureKind.MALFORMED, error.detail, raw_response, usage, provider_meta)
    except Exception as error:
        detail = f"checking the text raised {type(error).__name__}: {error}"
        return Failure(FailureKind.MALFORMED, detail, raw_response, usage, provider_meta)
    return Success(result, raw_response, usage, provider_meta)
