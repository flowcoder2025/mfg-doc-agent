"""No ``.match(`` call in the contract package (regex patterns are applied with ``fullmatch``).

The contract's patterns end in ``$``. pydantic's Rust regex and ECMA-262 read ``$`` as the
end of the text only, but Python's ``re`` lets it match before a final newline, so with
``re.match`` ``header.qty\\n`` or a file named ``step-1.json\\n`` would pass. Code in
``mdcontract`` therefore never calls ``.match``; it uses ``fullmatch`` (or ``search`` for a
pattern that looks for one character, like ``NON_BLANK_PATTERN``). Python JSON Schema
validators apply patterns with ``re.search`` too, so the written schemas end their patterns
with ``$(?![\\s\\S])`` instead (``mdcontract.schemas.TEXT_END``).

This file is part of the contract folder so that a copy of the contract can run it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import mdcontract

PACKAGE_DIR = Path(mdcontract.__file__).resolve().parent


def match_calls(source: str, name: str) -> list[str]:
    """``<file>:<line>`` of every call whose function is an attribute named ``match``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "match"
        ):
            found.append(f"{name}:{node.lineno}")
    return found


def test_the_contract_package_has_no_match_call() -> None:
    found: list[str] = []
    for path in sorted(PACKAGE_DIR.glob("*.py")):
        found.extend(match_calls(path.read_text(encoding="utf-8"), path.name))
    assert found == []


def test_planted_match_calls_are_found() -> None:
    planted = "import re\nok = re.match(r'^[0-9]+$', text)\nalso = PATTERN.match(text)\n"
    assert match_calls(planted, "x.py") == ["x.py:2", "x.py:3"]
    assert match_calls("ok = PATTERN.fullmatch(text)\n", "x.py") == []
