"""Constrained string types shared by the contract shapes.

Quantities, prices and amounts are decimal text, never floats. The model
output shape (``extraction.Model*``) does not use these constrained types:
its JSON Schema must stay free of patterns and length limits (T-CON 2).

Patterns end in ``$``. pydantic applies them with its Rust regex engine, where ``$`` is
the end of the text only. Python's ``re`` lets ``$`` match before a final newline too, so
contract code applies these patterns with ``fullmatch``, never ``match``
(``contract/tests/test_no_match_call.py``). ECMA-262 reads ``$`` as the end of the text,
but JSON Schema validators written in Python (``jsonschema``) apply a pattern with
``re.search``; ``mdcontract.schemas`` therefore writes every final ``$`` as
``$(?![\\s\\S])``, which is the true end in both.

Patterns name their characters: no ``\\s``, ``\\S``, ``\\d`` or ``\\w``, which Python, Rust
and ECMA-262 each read as a different set. Whitespace is ``WHITE_SPACE`` spelled out as
``\\xHH`` and ``\\uHHHH`` escapes (``tests/test_pattern_engines.py``).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import StringConstraints

WHITE_SPACE: frozenset[str] = frozenset(
    chr(cp)
    for cp in (
        *range(0x0009, 0x000D + 1),
        0x0020,
        0x0085,
        0x00A0,
        0x1680,
        *range(0x2000, 0x200A + 1),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    )
)
"""The characters with the Unicode White_Space property (RULES.md K42): the "공백" of 5.4,
of a blank value (K23) and of a blank reason (K36), K50. Not ``str.isspace``, which adds
U+001C to U+001F, and not the ``\\s`` of any one regex engine (Rust, Python and ECMA-262
each mean a different set)."""


def _class_escape(char: str) -> str:
    code = ord(char)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


WHITE_SPACE_CLASS = "".join(_class_escape(c) for c in sorted(WHITE_SPACE))
"""The body of a regex character class holding exactly ``WHITE_SPACE``."""

NON_BLANK_PATTERN = "[^" + WHITE_SPACE_CLASS + "]"
"""Matches one character outside ``WHITE_SPACE``. The characters are spelled as ``\\xHH``
and ``\\uHHHH`` escapes, which Python ``re``, pydantic's Rust regex and ECMA-262 (JSON
Schema) all read the same way."""


def is_blank_reason(text: str) -> bool:
    """A reason that is empty or only ``WHITE_SPACE`` characters is blank (K36, K50).

    ``approve`` and ``hold`` treat a blank reason as no reason. The pattern of
    ``NonBlankText`` refuses exactly the texts this function calls blank.
    """
    return all(char in WHITE_SPACE for char in text)


DECIMAL_PATTERN = r"^(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$"
INT_PATTERN = r"^(0|[1-9][0-9]*)$"
BIZ_NO_PATTERN = r"^[0-9]{10}$"
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]*$"
LINE_ID_PATTERN = r"^p[1-9][0-9]*-[1-9][0-9]*$"
PO_NUMBER_PATTERN = "^[^#" + WHITE_SPACE_CLASS + "]+$"
PO_LINE_PATTERN = "^[^#" + WHITE_SPACE_CLASS + "]+#[1-9][0-9]*$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"

SURROGATE_CLASS = "\\ud800-\\udfff"
"""The body of a regex character class holding the surrogate code points U+D800..U+DFFF.

A JSON string may carry a lone surrogate (``"\\ud800"``), and Python ``re`` and ECMA-262
can see it. pydantic refuses such text before any pattern (it is not a Unicode scalar
value), and its Rust regex cannot even write the range. So the pydantic patterns leave it
out, and ``refuse_surrogates`` adds it for the engines that see it."""

_PO_CLASS = "[^#" + WHITE_SPACE_CLASS + "]"


NON_BLANK_TEXT_PATTERN = (
    f"^[{WHITE_SPACE_CLASS}]*[^{WHITE_SPACE_CLASS}{SURROGATE_CLASS}][^{SURROGATE_CLASS}]*$"
)
"""``NON_BLANK_PATTERN`` for the engines that see surrogates (the written schemas only).

pydantic refuses a text with a lone surrogate anywhere, before the pattern. A pattern that
looks for one character cannot say that, so this one reads the whole text: white space, the
first character that is not, then anything (line breaks too), with no surrogate. The leading
white space and the character after it share no character, so a refusal takes time linear in
the length."""


def refuse_surrogates(pattern: str) -> str:
    """The pattern for Python ``re`` and ECMA-262: the purchase order class
    ``[^#<WHITE_SPACE>]`` also refuses the surrogates, as pydantic does. Other patterns
    are returned as they are: the ASCII classes hold no surrogate, and ``NON_BLANK_PATTERN``
    is written as ``NON_BLANK_TEXT_PATTERN`` instead (``mdcontract.schemas``)."""
    return pattern.replace(_PO_CLASS, "[^#" + WHITE_SPACE_CLASS + SURROGATE_CLASS + "]")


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
"""Purchase order number. Contains no ``#`` and no ``WHITE_SPACE`` character."""

PoLineRef = Annotated[str, StringConstraints(pattern=PO_LINE_PATTERN)]
"""Reference to a purchase order line: ``<po number>#<line_no>``."""

Sha256Hex = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
"""Lowercase hexadecimal SHA-256 digest."""

NonEmptyText = Annotated[str, StringConstraints(min_length=1)]

NonBlankText = Annotated[str, StringConstraints(pattern=NON_BLANK_PATTERN)]
"""Text with at least one character outside ``WHITE_SPACE`` (a reason, RULES.md K36, K50).
The texts its pattern refuses are exactly those ``is_blank_reason`` calls blank; pydantic
also refuses any text with a lone surrogate, and so does the written schema."""
