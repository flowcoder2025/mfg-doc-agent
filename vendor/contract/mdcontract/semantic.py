"""Semantic checks on an extraction result (FIELDS.md 5.1, 뜻 검사).

These run after the structural check (the pydantic shape) and separately
from it. Any finding makes the model's response a malformed failure.

The four checks:

1. ``read_without_value``: status is ``read`` but ``value`` is null or blank. Blank is
   empty or only ``WHITE_SPACE`` characters (K23 "공백뿐인 값", K50).
2. ``value_without_read``: status is not ``read`` but ``value`` is not null.
3. ``page_out_of_range``: a ``page`` (of a Line or of a Field) is outside
   ``1..page_count``.
4. ``other_with_content``: ``doc_type`` is ``other`` and there is a Line or a
   header field with status ``read``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from ._types import WHITE_SPACE
from .enums import DocType, FieldStatus, SemanticCode
from .extraction import HEADER_FIELDS, LINE_FIELDS, ExtractionResult, Field


@dataclass(frozen=True)
class SemanticError:
    code: SemanticCode
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.code.value} at {self.path}: {self.message}"


def _fields(result: ExtractionResult) -> Iterator[tuple[str, Field]]:
    for name in HEADER_FIELDS:
        yield f"header.{name}", getattr(result.header, name)
    for line in result.lines:
        for name in LINE_FIELDS:
            yield f"line:{line.line_id}.{name}", getattr(line, name)


def semantic_errors(result: ExtractionResult, page_count: int) -> list[SemanticError]:
    """Return every semantic violation in ``result`` for a document of ``page_count`` pages."""
    if page_count < 1:
        raise ValueError("page_count must be at least 1")
    errors: list[SemanticError] = []

    def page_ok(page: int) -> bool:
        return 1 <= page <= page_count

    for line in result.lines:
        if not page_ok(line.page):
            errors.append(
                SemanticError(
                    SemanticCode.PAGE_OUT_OF_RANGE,
                    f"line:{line.line_id}",
                    f"line page {line.page} outside 1..{page_count}",
                )
            )

    for path, field in _fields(result):
        is_read = field.status is FieldStatus.READ
        if is_read and (field.value is None or all(c in WHITE_SPACE for c in field.value)):
            errors.append(
                SemanticError(SemanticCode.READ_WITHOUT_VALUE, path, "status read, value empty")
            )
        if not is_read and field.value is not None:
            errors.append(
                SemanticError(
                    SemanticCode.VALUE_WITHOUT_READ,
                    path,
                    f"status {field.status.value}, value present",
                )
            )
        if field.page is not None and not page_ok(field.page):
            errors.append(
                SemanticError(
                    SemanticCode.PAGE_OUT_OF_RANGE,
                    path,
                    f"field page {field.page} outside 1..{page_count}",
                )
            )

    if result.doc_type is DocType.OTHER:
        if result.lines:
            errors.append(
                SemanticError(
                    SemanticCode.OTHER_WITH_CONTENT,
                    "lines",
                    f"doc_type other with {len(result.lines)} line(s)",
                )
            )
        for name in HEADER_FIELDS:
            if getattr(result.header, name).status is FieldStatus.READ:
                errors.append(
                    SemanticError(
                        SemanticCode.OTHER_WITH_CONTENT,
                        f"header.{name}",
                        "doc_type other with a read header field",
                    )
                )
    return errors
