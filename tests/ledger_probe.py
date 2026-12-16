"""A second process that approves, holds or edits on a file database (T-APR 10, G3, G4).

``python -m tests.ledger_probe <barrier fd>`` sets Django up on the database of
``MDA_DATA_DIR`` (as the worker does), connects, and prints ``ready``. Then, for each
request (one JSON object per line on standard input) it prints ``armed``, blocks until it
can read one byte from the inherited pipe ``<barrier fd>``, carries the request out with the
functions the screen calls, and prints the result as one JSON object. The parent writes the
request to both probes, waits for both ``armed``, and then writes two bytes to the pipe in
one call, so both start at the same moment without a sleep deciding the order.

Requests have the fields a review screen's form sends (WI-012 posts the same, ``docs/LEDGER.md``):

* ``{"action": "approve", "document": <id>, "row_version": <int>, "digest": <text>,
  "reason": <text or null>}``
* ``{"action": "hold", "document": <id>, "row_version": <int>, "reason": <text>}``
* ``{"action": "edit", "document": <id>, "extraction_version": <int>, "path": <text>,
  "value": <text>}``

Results: ``{"outcome": <ActionOutcome value>, "why": <ConflictWhy or NotApprovableWhy value
or null>}`` for approve and hold; ``{"outcome": "written"}`` or ``{"outcome": "refused",
"why": <message>}`` for an edit; ``{"outcome": "error", "why": <repr>}`` for any exception.
The probe ends at the end of standard input.
"""

import json
import os
import sys
from typing import assert_never

ACTOR = "probe"


def _result(request: dict[str, object]) -> dict[str, object]:
    from mda.ledger import (
        AlreadyApproved,
        Approved,
        ApproveResult,
        Conflict,
        Held,
        HoldResult,
        NotApprovable,
        approve,
        hold,
        outcome_of,
    )
    from mda.review_writes import WriteRefused, write_field_edit

    action = request["action"]
    document = request["document"]
    assert isinstance(document, int)
    found: ApproveResult | HoldResult
    if action == "approve":
        row_version, digest, reason = request["row_version"], request["digest"], request["reason"]
        assert isinstance(row_version, int)
        assert isinstance(digest, str)
        assert reason is None or isinstance(reason, str)
        found = approve(document, row_version, digest, reason, ACTOR)
    elif action == "hold":
        row_version, reason = request["row_version"], request["reason"]
        assert isinstance(row_version, int)
        assert isinstance(reason, str)
        found = hold(document, row_version, reason, ACTOR)
    elif action == "edit":
        version, path, value = request["extraction_version"], request["path"], request["value"]
        assert isinstance(version, int)
        assert isinstance(path, str)
        assert isinstance(value, str)
        try:
            write_field_edit(document, path, value, extraction_version=version, actor=ACTOR)
        except WriteRefused as error:
            return {"outcome": "refused", "why": str(error)}
        return {"outcome": "written", "why": None}
    else:
        raise ValueError(f"unknown action {action!r}")
    why: str | None
    match found:
        case Conflict() | NotApprovable():
            why = found.why.value
        case Approved() | AlreadyApproved() | Held():
            why = None
        case _:
            assert_never(found)
    return {"outcome": outcome_of(found).value, "why": why}


def main(argv: list[str]) -> int:
    barrier = int(argv[1])
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mda.settings")
    import django

    django.setup()
    from django.db import connection

    connection.ensure_connection()
    print("ready", flush=True)
    for text in sys.stdin:
        request = json.loads(text)
        print("armed", flush=True)
        if os.read(barrier, 1) != b"g":
            return 1
        try:
            answer = _result(request)
        except Exception as error:  # reported to the parent, which fails the test
            answer = {"outcome": "error", "why": repr(error)}
        print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
