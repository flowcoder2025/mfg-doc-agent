"""Canonical text for numbers and the canonical serialization behind ``input_hashes`` and the
decision digest (RULES.md 5.6: "직렬화는 키를 정렬하고, 수는 소수 글자로, 유리수는 분자와
분모로 적는다").

* ``Json`` has no ``int`` or ``float``: every number is written as text first, so the bytes
  do not depend on how a JSON library writes numbers.
* ``canonical_bytes`` sorts the keys of every object, writes no spaces and escapes every
  character outside ASCII. A mapping's insertion order therefore does not reach the bytes.
* ``int_text``, ``decimal_text`` and ``rational_json`` write integers without calling
  ``str`` on more than ``_CHUNK_DIGITS`` digits at a time. Python refuses to convert an
  integer of more digits than the interpreter's limit to text (4,300 by default, 640 at the
  lowest a process can set), and a long decimal part makes an exact ``Fraction`` with a
  numerator and a denominator of that many digits. ``digits_to_int`` is the reverse.

The module is pure (it is imported by ``mda/reconcile.py``; see
``tools/repo_rules/reconcile_purity.py``).
"""

from __future__ import annotations

import hashlib
import json
import re
from fractions import Fraction
from typing import Final

__all__ = [
    "Json",
    "canonical_bytes",
    "decimal_fraction",
    "decimal_text",
    "digits_to_int",
    "int_text",
    "rational_json",
    "sha256_json",
]

type Json = str | bool | list[Json] | dict[str, Json] | None
"""A JSON value with every number already written as text."""

_CHUNK_DIGITS: Final = 500
"""Digits converted per ``str`` or ``int`` call: below 640, the lowest limit a process can
set on converting between integers and text (``sys.int_info.str_digits_check_threshold``)."""
_CHUNK: Final = 10**_CHUNK_DIGITS


def int_text(value: int) -> str:
    """The decimal text of an integer of any size, without an exponent or leading zeros."""
    if value < 0:
        return "-" + int_text(-value)
    if value < _CHUNK:
        return str(value)
    chunks: list[str] = []
    rest = value
    while rest >= _CHUNK:
        rest, low = divmod(rest, _CHUNK)
        chunks.append(str(low).zfill(_CHUNK_DIGITS))
    chunks.append(str(rest))
    return "".join(reversed(chunks))


def digits_to_int(digits: str) -> int:
    """The integer an ASCII digit string stands for, of any length."""
    value = 0
    for start in range(0, len(digits), _CHUNK_DIGITS):
        chunk = digits[start : start + _CHUNK_DIGITS]
        value = value * 10 ** len(chunk) + int(chunk)
    return value


def _power_of_ten_exponent(denominator: int) -> int | None:
    """The smallest ``k`` such that ``denominator`` divides ``10**k``, or None when the
    denominator has a prime factor other than 2 and 5."""
    twos = fives = 0
    rest = denominator
    while rest % 2 == 0:
        rest //= 2
        twos += 1
    while rest % 5 == 0:
        rest //= 5
        fives += 1
    return max(twos, fives) if rest == 1 else None


def decimal_text(value: Fraction) -> str:
    """A non-negative terminating decimal as text: no exponent, no superfluous zeros
    (``DecimalText``, K33). ``12.5``, ``0.25``, ``1200``.

    Raises ``ValueError`` for a negative value or one that has no finite decimal form (such
    as 1/3); quantities in the rules are always terminating decimals (5.6, K22).
    """
    if value < 0:
        raise ValueError("decimal text is for non-negative values")
    exponent = _power_of_ten_exponent(value.denominator)
    if exponent is None:
        raise ValueError("the value has no finite decimal form")
    if exponent == 0:
        return int_text(value.numerator)
    scaled = value.numerator * (10**exponent // value.denominator)
    digits = int_text(scaled).rjust(exponent + 1, "0")
    whole, fraction = digits[:-exponent], digits[-exponent:].rstrip("0")
    return whole if fraction == "" else f"{whole}.{fraction}"


_DECIMAL: Final = re.compile(r"(0|[1-9][0-9]*)(?:\.([0-9]*[1-9]))?")
"""``DecimalText`` (the contract's ``DECIMAL_PATTERN``), applied with ``fullmatch``."""


def decimal_fraction(text: str) -> Fraction:
    """The exact value of a ``DecimalText`` (master data quantities, prices, factors,
    tolerances). Raises ``ValueError`` for any other text."""
    match = _DECIMAL.fullmatch(text)
    if match is None:
        raise ValueError("not a decimal text")
    whole, fraction = match.group(1), match.group(2) or ""
    scale = 10 ** len(fraction)
    return Fraction(digits_to_int(whole) * scale + digits_to_int(fraction or "0"), scale)


def rational_json(value: Fraction) -> dict[str, Json]:
    """A rational number as its numerator and denominator in lowest terms (5.6)."""
    return {"num": int_text(value.numerator), "den": int_text(value.denominator)}


def _require_text_numbers(value: object) -> None:
    """Refuse a number that is not written as text (a model dump could hold one)."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, list):
        for item in value:
            _require_text_numbers(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("canonical JSON object keys are text")
            _require_text_numbers(item)
        return
    raise TypeError(f"canonical JSON holds text, booleans and null only, not {type(value)}")


def canonical_bytes(value: Json) -> bytes:
    """The canonical serialization: keys sorted, no spaces, ASCII only (5.6)."""
    _require_text_numbers(value)
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return text.encode("ascii")


def sha256_json(value: Json) -> str:
    """The SHA-256 of ``canonical_bytes(value)``, as lowercase hex."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()
