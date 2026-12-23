"""T-APR 2: an approved or held document takes no further change, refused by the functions
and by the database triggers of plan 4 (``mda/migrations/0003_approve_ledger.py``,
``0004_replace_keys.py``). The trigger side sends SQL directly, in autocommit, as a program
going around the functions would. The other side: the triggers leave the normal paths open
(reads, re-reads, writes before a decision, other documents' approvals and holds).

What the triggers guard is the normal service path and mistakes (plan 4); someone who
opens the database file and drops a trigger or turns it off is outside it.
"""

import importlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.db import IntegrityError, connection, transaction
from mdcontract.enums import ChoiceKind, DocStatus

from mda.extract.fake import FakeExtractor
from mda.jobs import RereadRefused, reread, run_pending, worker_lock
from mda.ledger import (
    AlreadyApproved,
    Approved,
    Conflict,
    ConflictWhy,
    Held,
    NotApprovable,
    NotApprovableWhy,
    approve,
    hold,
)
from mda.master import load_master
from mda.models import Document
from mda.review_inputs import reconcile_document, review_view
from mda.review_writes import (
    WriteRefused,
    write_choice,
    write_confirmed_qty,
    write_field_edit,
)
from tests.case_builders import FAKE
from tests.ledger_builders import (
    ACTOR,
    REASON,
    approve_now,
    fresh,
    hold_now,
    initial,
    note,
    read_note,
    state,
)
from tests.reconcile_builders import world

MIGRATION = importlib.import_module("mda.migrations.0003_approve_ledger")
KEYS_MIGRATION = importlib.import_module("mda.migrations.0004_replace_keys")
NOW = "2026-12-09 00:00:00"
REFUSED = "approved or held|never changed|keeps its status"
type Value = int | str | None
"""A column value of these tables, as SQL takes and gives it."""


@dataclass(frozen=True)
class Decided:
    document: Document  # approved or held, with a row in every frozen table
    other: Document  # under review, with the same rows
    status: DocStatus


def _with_rows(number: str) -> Document:
    """A clean note with a field edit, a choice and a confirmed quantity (all keep it
    clean: a note filled in, the order it names, the stated quantity)."""
    document = read_note(note(60, number))
    write_field_edit(document.pk, "line:p1-1.note", "메모", extraction_version=1, actor=ACTOR)
    write_choice(document.pk, ChoiceKind.PO, "doc", "PO-1001", extraction_version=1, actor=ACTOR)
    write_confirmed_qty(document.pk, "p1-1", 60, extraction_version=1, actor=ACTOR)
    return fresh(document)


@pytest.fixture(params=[DocStatus.APPROVED, DocStatus.HELD])
def decided(app_db: Path, request: pytest.FixtureRequest) -> Decided:
    status: DocStatus = request.param
    load_master(world(), initial(qty="1000"))
    document = _with_rows("TS-TR1")
    other = _with_rows("TS-TR2")
    if status is DocStatus.APPROVED:
        assert isinstance(approve_now(document), Approved)
    else:
        assert isinstance(hold_now(document), Held)
    return Decided(fresh(document), other, status)


def sql(statement: str, params: Sequence[Value] | None = None) -> None:
    assert not connection.in_atomic_block
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


def test_every_trigger_is_in_the_database(app_db: Path) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        found = {row[0] for row in cursor.fetchall()}
    expected = {name for name, _statement in (*MIGRATION.TRIGGERS, *KEYS_MIGRATION.TRIGGERS)}
    assert len(expected) == (3 * 3 + 4 + 5 * 3) + (4 * 2 + 3 + 1)
    assert found == expected


# --- the functions --------------------------------------------------------------------------


def test_tapr2_the_functions_refuse(decided: Decided) -> None:
    document = decided.document
    before = state(document)
    result = reconcile_document(document.pk)
    writes: list[Callable[[], object]] = [
        lambda: write_field_edit(
            document.pk, "line:p1-1.qty", "1", extraction_version=1, actor=ACTOR
        ),
        lambda: write_choice(
            document.pk, ChoiceKind.PO, "doc", "PO-1", extraction_version=1, actor=ACTOR
        ),
        lambda: write_confirmed_qty(document.pk, "p1-1", 1, extraction_version=1, actor=ACTOR),
    ]
    for write in writes:
        with pytest.raises(WriteRefused, match=decided.status.value):
            write()
    with pytest.raises(RereadRefused):
        reread(document.pk, actor=ACTOR)
    view = review_view(document.pk)
    expected = (
        AlreadyApproved()
        if decided.status is DocStatus.APPROVED
        else NotApprovable(NotApprovableWhy.STATUS)
    )
    assert approve(document.pk, view.row_version, view.digest or "", REASON, ACTOR) == expected
    assert hold(document.pk, view.row_version, REASON, ACTOR) == Conflict(ConflictWhy.STATUS)
    assert state(document) == before
    assert reconcile_document(document.pk) == result


# --- the triggers ---------------------------------------------------------------------------


def _inserts(document_id: int, job_id: int) -> dict[str, tuple[str, list[int | str]]]:
    return {
        "mda_extraction": (
            "INSERT INTO mda_extraction (document_id, version, job_id, config_id, result_json,"
            " raw_response_path, created_at) VALUES (%s, 9, %s, 'sql', '{}', 'x', %s)",
            [document_id, job_id, NOW],
        ),
        "mda_fieldedit": (
            "INSERT INTO mda_fieldedit (document_id, extraction_version, path, value, actor, at)"
            " VALUES (%s, 1, 'header.po_number', 'PO-1', 'sql', %s)",
            [document_id, NOW],
        ),
        "mda_choice": (
            "INSERT INTO mda_choice (document_id, extraction_version, kind, target, value, actor,"
            " at) VALUES (%s, 1, 'po', 'doc', 'PO-1', 'sql', %s)",
            [document_id, NOW],
        ),
        "mda_confirmedqty": (
            "INSERT INTO mda_confirmedqty (document_id, extraction_version, line_id, qty, actor,"
            " at) VALUES (%s, 1, 'p1-1', '1', 'sql', %s)",
            [document_id, NOW],
        ),
        "mda_allocation": (
            "INSERT INTO mda_allocation (document_id, line_id, po_line, qty_base)"
            " VALUES (%s, 'p1-9', 'PO-1001#1', '1')",
            [document_id],
        ),
    }


def _new_job(document_id: int) -> int:
    """A finished job row (jobs are not frozen) for an extraction row to point to."""
    sql(
        "INSERT INTO mda_job (document_id, config_id, status, failure_detail, attempt,"
        " created_at) VALUES (%s, 'sql', 'succeeded', '', 99, %s)",
        [document_id, NOW],
    )
    with connection.cursor() as cursor:
        cursor.execute("SELECT max(id) FROM mda_job WHERE document_id = %s", [document_id])
        row = cursor.fetchone()
    assert row is not None
    found: object = row[0]
    assert isinstance(found, int)
    return found


def rows(table: str, document_id: int | None = None) -> int:
    where = "" if document_id is None else " WHERE document_id = %s"
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT count(*) FROM {table}{where}", [] if document_id is None else [document_id]
        )
        row = cursor.fetchone()
    assert row is not None
    found: object = row[0]
    assert isinstance(found, int)
    return found


FROZEN_COLUMNS = {
    "mda_extraction": "config_id",
    "mda_fieldedit": "value",
    "mda_choice": "value",
    "mda_confirmedqty": "qty",
    "mda_allocation": "qty_base",
}


def test_tapr2_the_triggers_refuse(decided: Decided) -> None:
    document, other = decided.document, decided.other
    before = state(document)
    other_before = state(other)
    result = reconcile_document(document.pk)
    # The status of an approved or held document stays.
    for status in DocStatus:
        if status is not decided.status:
            with pytest.raises(IntegrityError, match="keeps its status"):
                sql(
                    "UPDATE mda_document SET status = %s WHERE id = %s", [status.value, document.pk]
                )
    # No row of the document is added, changed or removed.
    job = _new_job(document.pk)
    for table, (statement, params) in _inserts(document.pk, job).items():
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(statement, params)
        if rows(table, document.pk) == 0:
            # A held document has no allocation: an UPDATE or DELETE touches no row.
            assert (table, decided.status) == ("mda_allocation", DocStatus.HELD)
            continue
        column = FROZEN_COLUMNS[table]
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(f"UPDATE {table} SET {column} = {column} WHERE document_id = %s", [document.pk])
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(f"DELETE FROM {table} WHERE document_id = %s", [document.pk])
    # Nor moved over from another document.
    for table in ("mda_fieldedit", "mda_choice", "mda_confirmedqty"):
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(
                f"UPDATE {table} SET document_id = %s WHERE document_id = %s",
                [document.pk, other.pk],
            )
    # Events, allocations and snapshots never change, whoever's (the decided document's
    # allocations meet the frozen-document trigger as well; whichever fires first refuses).
    for table in ("mda_event", "mda_allocation", "mda_decisionsnapshot"):
        if rows(table) == 0:
            assert (table, decided.status) == ("mda_allocation", DocStatus.HELD)
            continue
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(f"UPDATE {table} SET id = id")
        with pytest.raises(IntegrityError, match=REFUSED):
            sql(f"DELETE FROM {table}")
    sql("DELETE FROM mda_job WHERE id = %s", [job])
    assert state(document) == before
    assert state(other) == other_before
    assert reconcile_document(document.pk) == result


def _columns(table: str) -> list[str]:
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA table_info({table})")
        return [str(row[1]) for row in cursor.fetchall()]


def _replace_row(table: str, row_id: int, changes: dict[str, int | str]) -> None:
    """``INSERT OR REPLACE`` a copy of a row with some columns changed: SQLite removes the
    row it replaces without firing DELETE triggers."""
    columns = _columns(table)
    picked = ", ".join("%s" if column in changes else column for column in columns)
    params: list[int | str] = [changes[column] for column in columns if column in changes]
    sql(
        f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) "
        f"SELECT {picked} FROM {table} WHERE id = %s",
        [*params, row_id],
    )


def _row_id(table: str, document_id: int) -> int:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT max(id) FROM {table} WHERE document_id = %s", [document_id])
        row = cursor.fetchone()
    assert row is not None
    found: object = row[0]
    assert isinstance(found, int)
    return found


def test_tapr2_a_replace_goes_around_no_trigger(decided: Decided) -> None:
    # INSERT OR REPLACE and UPDATE OR REPLACE remove the row they replace without a DELETE
    # trigger: each is refused before it removes a row of the decided document.
    document, other = decided.document, decided.other
    before = state(document)
    other_before = state(other)
    result = reconcile_document(document.pk)
    attempts: list[Callable[[], None]] = [
        # The document row again, under review.
        lambda: _replace_row("mda_document", document.pk, {"status": "review"}),
        lambda: sql(
            "UPDATE OR REPLACE mda_document SET id = %s WHERE id = %s", [document.pk, other.pk]
        ),
        lambda: sql("DELETE FROM mda_document WHERE id = %s", [document.pk]),
        # Its event, its snapshot (by id and by document).
        lambda: _replace_row(
            "mda_event", _row_id("mda_event", document.pk), {"to_status": "review"}
        ),
        lambda: _replace_row(
            "mda_decisionsnapshot", _row_id("mda_decisionsnapshot", document.pk), {"digest": "x"}
        ),
        lambda: sql(
            "INSERT OR REPLACE INTO mda_decisionsnapshot (document_id, result_json, digest,"
            " created_at) VALUES (%s, NULL, NULL, %s)",
            [document.pk, NOW],
        ),
        # Its field edit, replaced by one of the other document, by insert and by update.
        lambda: _replace_row(
            "mda_fieldedit", _row_id("mda_fieldedit", document.pk), {"document_id": other.pk}
        ),
        lambda: sql(
            "UPDATE OR REPLACE mda_fieldedit SET id = %s WHERE id = %s",
            [_row_id("mda_fieldedit", document.pk), _row_id("mda_fieldedit", other.pk)],
        ),
    ]
    if decided.status is DocStatus.APPROVED:
        attempts.append(
            lambda: _replace_row(
                "mda_allocation", _row_id("mda_allocation", document.pk), {"qty_base": "1"}
            )
        )
    for attempt in attempts:
        with pytest.raises(IntegrityError, match=REFUSED):
            attempt()
    assert state(document) == before
    assert state(other) == other_before
    assert reconcile_document(document.pk) == result


# --- every unique key, read from the schema ---------------------------------------------------

GUARDED = tuple(
    dict.fromkeys(("mda_document", *MIGRATION.FROZEN_WITH_DOCUMENT, *MIGRATION.APPEND_ONLY))
)
"""The tables whose rows a REPLACE must not remove: the document row, the five frozen with a
decided document, the three append-only (plan 4)."""

NOT_GUARDED = ("mda_eventtext",)
"""A reason's text: neither frozen with the document nor append-only in plan 4 (its event
is). Left out of the unique-key test by name."""


def unique_keys(table: str) -> list[tuple[str, ...]]:
    """Every UNIQUE key of ``table`` as the database has it: the primary key (an INTEGER
    PRIMARY KEY is not in ``index_list``) and every unique index, whatever made it
    (``unique=True``, ``OneToOneField``, ``UniqueConstraint``)."""
    keys: list[tuple[str, ...]] = []
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA table_info({table})")
        primary = sorted((int(row[5]), str(row[1])) for row in cursor.fetchall() if row[5])
        if primary:
            keys.append(tuple(name for _order, name in primary))
        cursor.execute(f"PRAGMA index_list({table})")
        indexes = [(str(row[1]), bool(row[2])) for row in cursor.fetchall()]
        for index, unique in indexes:
            if not unique:
                continue
            cursor.execute(f'PRAGMA index_info("{index}")')
            columns = [row[2] for row in sorted(cursor.fetchall())]
            assert all(isinstance(column, str) for column in columns), f"{index}: an expression"
            key = tuple(str(column) for column in columns)
            if key not in keys:
                keys.append(key)
    return keys


def _row(table: str, row_id: int) -> dict[str, Value]:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {table} WHERE id = %s", [row_id])
        found = cursor.fetchone()
        names = [str(column[0]) for column in cursor.description]
    assert found is not None, f"{table} has no row {row_id}"
    return dict(zip(names, found, strict=True))


def _last_row(table: str, document_id: int) -> int | None:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT max(id) FROM {table} WHERE document_id = %s", [document_id])
        row = cursor.fetchone()
    assert row is not None
    found: object = row[0]
    assert found is None or isinstance(found, int)
    return found


def _spare_document() -> Document:
    """A document under review with append-only rows of its own (two allocations, a
    snapshot), put in by SQL: the triggers let them in for a document not decided."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT max(seq) FROM mda_document")
        row = cursor.fetchone()
    assert row is not None
    assert isinstance(row[0], int)
    spare = Document.objects.create(
        seq=row[0] + 1,
        sha256="0" * 64,
        original_name="spare.pdf",
        page_count=1,
        status=DocStatus.REVIEW.value,
    )
    for line in ("p1-1", "p1-2"):  # two: one to replace, one to move onto it
        sql(
            "INSERT INTO mda_allocation (document_id, line_id, po_line, qty_base)"
            " VALUES (%s, %s, 'PO-1001#1', '1')",
            [spare.pk, line],
        )
    sql(
        "INSERT INTO mda_decisionsnapshot (document_id, result_json, digest, created_at)"
        " VALUES (%s, NULL, NULL, %s)",
        [spare.pk, NOW],
    )
    return spare


def _victim(table: str, decided: Decided, spare: Document) -> int:
    """The row a REPLACE must not remove: the decided document's own, or for an
    append-only table with none of it (a held document has no allocation) the spare's."""
    if table == "mda_document":
        return decided.document.pk
    found = _last_row(table, decided.document.pk)
    if found is None:
        assert (table, decided.status) == ("mda_allocation", DocStatus.HELD)
        found = _last_row(table, spare.pk)
        assert found is not None
    return found


def _insert_values(
    table: str, key: tuple[str, ...], victim: dict[str, Value], decided: Decided
) -> dict[str, Value]:
    """The victim's row with every column of another unique key moved away from it, so
    the new row meets the victim through ``key`` only: ``id`` left to the database, the
    document the other one (under review, no allocation or snapshot of its own), ``seq``
    a free one, any other column the other document's value in the same table (kept when
    the other has no row there: then its key holds the moved document as well)."""
    others = {column for each in unique_keys(table) if each != key for column in each}
    values = dict(victim)
    decoy_id = None if table == "mda_document" else _last_row(table, decided.other.pk)
    for column in sorted(others - set(key)):
        if column == "id":
            del values[column]
        elif column == "document_id":
            values[column] = decided.other.pk
        elif column == "seq":
            with connection.cursor() as cursor:
                cursor.execute("SELECT max(seq) + 1 FROM mda_document")
                row = cursor.fetchone()
            assert row is not None
            values[column] = row[0]
        elif decoy_id is not None:
            values[column] = _row(table, decoy_id)[column]
    if table != "mda_document" and "document_id" not in key:
        # Also where no other key holds it: a row of the decided document would be refused
        # by the plain frozen INSERT check, whatever the REPLACE guard does.
        values["document_id"] = decided.other.pk
    return values


def _source(table: str, decided: Decided, spare: Document, victim: int) -> int:
    """A row, not the victim, that an UPDATE OR REPLACE moves onto the victim's key: the
    other document (or its row), for the append-only tables the spare's when the other has
    none."""
    if table == "mda_document":
        return decided.other.pk
    for owner in (decided.other.pk, spare.pk):
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT min(id) FROM {table} WHERE document_id = %s AND id != %s", [owner, victim]
            )
            row = cursor.fetchone()
        assert row is not None
        if isinstance(row[0], int):
            return row[0]
    raise AssertionError(f"{table}: no row but the victim to move")


def _refusal(statement: str, params: Sequence[Value]) -> str | None:
    """The database's refusal of ``statement``, or None when it went through."""
    try:
        sql(statement, params)
    except IntegrityError as error:
        return str(error)
    return None


def test_tapr2_no_replace_through_any_unique_key(decided: Decided) -> None:
    # INSERT OR REPLACE and UPDATE OR REPLACE remove the rows they meet on any UNIQUE key
    # without a DELETE trigger. Every unique key the schema has, of every guarded table, is
    # tried against a decided document's row (or an append-only row), and refused.
    document, other = decided.document, decided.other
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        tables = {str(row[0]) for row in cursor.fetchall()}
    assert set(GUARDED) | set(NOT_GUARDED) <= tables
    assert not set(GUARDED) & set(NOT_GUARDED)
    spare = _spare_document()
    before = state(document)
    other_before = state(other)
    result = reconcile_document(document.pk)
    found: dict[str, list[tuple[str, ...]]] = {table: unique_keys(table) for table in GUARDED}
    # The schema is read, not a list: the extraction's job (OneToOneField) is among them.
    assert ("job_id",) in found["mda_extraction"]
    assert all(("id",) in keys for keys in found.values())
    for table, keys in found.items():
        victim_id = _victim(table, decided, spare)
        for key in keys:
            victim = _row(table, victim_id)
            values = _insert_values(table, key, victim, decided)
            columns = ", ".join(values)
            marks = ", ".join(["%s"] * len(values))
            source = _source(table, decided, spare, victim_id)
            _row(table, source)  # an UPDATE of no row would refuse nothing
            sets = ", ".join(f"{column} = %s" for column in key)
            attempts = {
                "INSERT OR REPLACE": (
                    f"INSERT OR REPLACE INTO {table} ({columns}) VALUES ({marks})",
                    list(values.values()),
                ),
                "UPDATE OR REPLACE": (
                    f"UPDATE OR REPLACE {table} SET {sets} WHERE id = %s",
                    [*(victim[column] for column in key), source],
                ),
            }
            for how, (statement, params) in attempts.items():
                refusal = _refusal(statement, params)
                assert refusal is not None, f"{how} {table}({', '.join(key)}) was let through"
                assert re.search(REFUSED, refusal), f"{how} {table}({', '.join(key)}): {refusal}"
            assert _row(table, victim_id) == victim
    assert state(document) == before
    assert state(other) == other_before
    assert reconcile_document(document.pk) == result


# --- the key of a decided document's row (F1) --------------------------------------------------


ROWID_NAMES = ("rowid", "_rowid_", "oid")
"""The names SQLite takes for a table's rowid where the table has no column of that name.
No guarded table has one (``test_no_guarded_trigger_lists_the_rowid_in_update_of`` checks),
so here they mean the rowid."""


def test_tapr2_a_decided_document_keeps_its_id_and_seq(decided: Decided) -> None:
    # Moved to a free id inside a transaction (the foreign keys are checked at its end),
    # the document's rows would meet no decided status (the frozen triggers look the status
    # up by id) until it is moved back: 20 approved, then 100 allocated.
    document = decided.document
    before = state(document)
    with connection.cursor() as cursor:
        cursor.execute("SELECT max(id) + 1000, max(seq) + 1000 FROM mda_document")
        row = cursor.fetchone()
    assert row is not None
    free_id, free_seq = int(row[0]), int(row[1])

    def renumber_and_write(name: str) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE mda_document SET {name} = %s WHERE id = %s", [free_id, document.pk]
            )
            cursor.execute(
                "INSERT INTO mda_allocation (document_id, line_id, po_line, qty_base)"
                " VALUES (%s, 'p1-9', 'PO-1001#1', '80')",
                [document.pk],
            )
            cursor.execute(
                f"UPDATE mda_document SET {name} = %s WHERE id = %s", [document.pk, free_id]
            )

    # ``id`` and the three names SQLite gives the same column (the rowid): an ``UPDATE OF``
    # matches the names in SET, so a trigger listing ``id`` would not see ``SET rowid``.
    for name in ("id", *ROWID_NAMES):
        with pytest.raises(IntegrityError, match=REFUSED):
            renumber_and_write(name)
        assert state(document) == before, name
    with pytest.raises(IntegrityError, match=REFUSED), transaction.atomic():
        Document.objects.filter(pk=document.pk).update(id=free_id)
    with pytest.raises(IntegrityError, match=REFUSED):
        Document.objects.filter(pk=document.pk).update(seq=free_seq)
    # The same values written again change nothing and pass.
    sql("UPDATE mda_document SET id = id, seq = seq WHERE id = %s", [document.pk])
    assert state(document) == before
    assert fresh(document).seq == document.seq
    # A document under review may still be renumbered (nothing of it is frozen).
    other = decided.other
    Document.objects.filter(pk=other.pk).update(seq=free_seq)
    assert fresh(other).seq == free_seq


_COLUMN = r"""(?:"[^"]+"|\[[^\]]+\]|`[^`]+`|\w+)"""
_UPDATE_OF = re.compile(
    rf"\bUPDATE\s+OF\s*({_COLUMN}(?:\s*,\s*{_COLUMN})*)\s*\bON\b", re.IGNORECASE
)
"""The column list of a trigger's ``UPDATE OF``; which table it is on is not read from here
but from ``sqlite_master.tbl_name``."""


def rowid_alias(table: str) -> str | None:
    """The column that is ``table``'s rowid (an INTEGER PRIMARY KEY of one column), if any."""
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA table_info({table})")
        primary = [(str(row[1]), str(row[2])) for row in cursor.fetchall() if row[5]]
    if len(primary) == 1 and primary[0][1].upper() == "INTEGER":
        return primary[0][0]
    return None


def update_of_rowid(statement: str, alias: str) -> list[str]:
    """The names in the ``UPDATE OF`` column list of ``statement`` that are the rowid,
    without their identifier quotes (``"x"``, ``[x]``, `` `x` ``)."""
    match = _UPDATE_OF.search(statement)
    if match is None:
        # A list this does not read must not pass as a trigger without one.
        assert re.search(r"\bUPDATE\s+OF\b", statement, re.IGNORECASE) is None, statement
        return []
    names = [part.strip().strip('"`[]').lower() for part in match.group(1).split(",")]
    rowid = {alias.lower(), *ROWID_NAMES}
    return [name for name in names if name in rowid]


def rowid_listed() -> tuple[int, list[str]]:
    """How many triggers of the database are on guarded tables, and the rowid names their
    ``UPDATE OF`` lists hold. ``tbl_name`` is spelled as the CREATE TRIGGER spelled it, and
    SQLite's names ignore case."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'trigger'")
        triggers = [(str(row[0]), str(row[1]).lower(), str(row[2])) for row in cursor.fetchall()]
    checked = 0
    found: list[str] = []
    for name, table, statement in triggers:
        if table not in GUARDED:
            continue
        alias = rowid_alias(table)
        assert alias is not None, table
        assert not {column.lower() for column in _columns(table)} & set(ROWID_NAMES), table
        checked += 1
        found += [f"{name}: {column}" for column in update_of_rowid(statement, alias)]
    return checked, found


def test_no_guarded_trigger_lists_the_rowid_in_update_of(app_db: Path) -> None:
    # A trigger ``BEFORE UPDATE OF id`` does not fire for ``SET rowid = ...`` (nor
    # ``_rowid_``, ``oid``), which changes the same column: a guard on the row's key must
    # name no columns. The check itself catches the shape 0004 had before, however the
    # column and the table are quoted.
    for event, names in {
        "UPDATE OF id, seq ON mda_document": ["id"],
        "UPDATE OF id ON [mda_document]": ["id"],
        "UPDATE OF id ON `mda_document`": ["id"],
        'UPDATE OF "id" ON "mda_document"': ["id"],
        'UPDATE OF"id"ON[mda_document]': ["id"],
        "UPDATE OF seq, [id], `rowid` ON mda_document": ["id", "rowid"],
        "update of\n  seq,\n  ID\non mda_document": ["id"],
        'UPDATE OF status, "seq" ON mda_document': [],
        "UPDATE ON mda_document": [],
    }.items():
        statement = f"CREATE TRIGGER t BEFORE {event} WHEN 1 BEGIN SELECT 1; END"
        assert update_of_rowid(statement, "id") == names, event
    checked, found = rowid_listed()
    assert checked > 0
    assert found == []
    # A trigger that has the shape is found in the database however it spells the table.
    sql("CREATE TRIGGER planted BEFORE UPDATE OF id ON MDA_DOCUMENT WHEN 0 BEGIN SELECT 1; END")
    assert rowid_listed() == (checked + 1, ["planted: id"])


def test_append_only_rows_change_for_no_document(app_db: Path) -> None:
    # Events, allocations and snapshots of a document under review: only the append-only
    # triggers stand in the way (the document is not decided).
    load_master(world(), initial())
    document = read_note(note(60, "TS-TR3"))  # under review: its upload and read events
    sql(
        "INSERT INTO mda_allocation (document_id, line_id, po_line, qty_base)"
        " VALUES (%s, 'p1-1', 'PO-1001#1', '1')",
        [document.pk],
    )
    sql(
        "INSERT INTO mda_decisionsnapshot (document_id, result_json, digest, created_at)"
        " VALUES (%s, NULL, NULL, %s)",
        [document.pk, NOW],
    )
    updates = {
        "mda_event": "actor = 'x'",
        "mda_allocation": "qty_base = '2'",
        "mda_decisionsnapshot": "digest = 'x'",
    }
    for table, change in updates.items():
        assert rows(table, document.pk) > 0
        with pytest.raises(IntegrityError, match="never changed: UPDATE"):
            sql(f"UPDATE {table} SET {change} WHERE document_id = %s", [document.pk])
        with pytest.raises(IntegrityError, match="never changed: DELETE"):
            sql(f"DELETE FROM {table} WHERE document_id = %s", [document.pk])


# --- the normal paths stay open --------------------------------------------------------------


def test_the_triggers_leave_the_normal_paths_open(decided: Decided) -> None:
    other = decided.other
    # SQL that the triggers refuse for the decided document goes through for one under
    # review (and is taken back: these tables are not append-only).
    job = _new_job(other.pk)
    for table, (statement, params) in _inserts(other.pk, job).items():
        if table in ("mda_extraction", "mda_allocation"):
            continue  # a stray extraction version or allocation would change the result
        sql(statement, params)
        sql(f"DELETE FROM {table} WHERE actor = 'sql'")
    sql("DELETE FROM mda_job WHERE id = %s", [job])
    # The functions: writes, a re-read with a new worker read, an approval and a hold.
    version = review_view(other.pk).extraction_version
    write_field_edit(other.pk, "line:p1-1.note", "다시", extraction_version=version, actor=ACTOR)
    reread(other.pk, actor=ACTOR, reason="다시 읽는다")
    assert fresh(other).status == DocStatus.QUEUED.value
    with worker_lock() as lock:
        run_pending(lock, FakeExtractor(), FAKE)
    assert fresh(other).status == DocStatus.REVIEW.value
    assert review_view(other.pk).extraction_version == version + 1
    assert isinstance(hold_now(other), Held)
    third = read_note(note(30, "TS-TR4"))
    assert isinstance(approve_now(third, REASON), Approved)
