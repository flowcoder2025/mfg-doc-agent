"""Constrained string types shared by the contract shapes.

Quantities, prices and amounts are decimal text, never floats. The model
output shape (``extraction.Model*``) does not use these constrained types:
its JSON Schema must stay free of patterns and length limits (T-CON 2).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import StringConstraints

DECIMAL_PATTERN = r"^(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$"
INT_PATTERN = r"^(0|[1-9][0-9]*)$"
BIZ_NO_PATTERN = r"^[0-9]{10}$"
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]*$"
LINE_ID_PATTERN = r"^p[1-9][0-9]*-[1-9][0-9]*$"
PO_NUMBER_PATTERN = r"^[^#\s]+$"
PO_LINE_PATTERN = r"^[^#\s]+#[1-9][0-9]*$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"

DecimalText = Annotated[str, StringConstraints(pattern=DECIMAL_PATTERN)]
"""Non-negative decimal written as text without exponent or superfluous zeros
(RULES.md K33), e.g. ``"1200"`` or ``"12.5"``; not ``"12.50"`` or ``"012"``."""

IntText = Annotated[str, StringConstraints(pattern=INT_PATTERN)]
"""Non-negative integer written as text, e.g. ``"40"``."""

BizNo = Annotated[str, StringConstraints(pattern=BIZ_NO_PATTERN)]
"""Business registration number: exactly ten digits, no hyphens."""

Ident = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
"""Identifier usable as a file or folder name (doc_id, case_id)."""

LineId = Annotated[str, StringConstraints(pattern=LINE_ID_PATTERN)]
"""``p{page}-{n}``: page number and order of the Line within that page, both from 1."""

PoNumber = Annotated[str, StringConstraints(pattern=PO_NUMBER_PATTERN)]
"""Purchase order number. Contains no ``#`` and no whitespace."""

PoLineRef = Annotated[str, StringConstraints(pattern=PO_LINE_PATTERN)]
"""Reference to a purchase order line: ``<po number>#<line_no>``."""

Sha256Hex = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
"""Lowercase hexadecimal SHA-256 digest."""

NonEmptyText = Annotated[str, StringConstraints(min_length=1)]

NonBlankText = Annotated[str, StringConstraints(pattern=r"\S")]
"""Text with at least one character that is not whitespace (a reason, RULES.md K36)."""
