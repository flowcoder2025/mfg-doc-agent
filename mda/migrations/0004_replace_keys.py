# Written by hand: triggers only (docs/LEDGER.md, "What the database guards").
#
# 0003 refused a REPLACE through the primary key (and a few keys named by hand). An
# ``INSERT OR REPLACE`` or ``UPDATE OR REPLACE`` removes every row the new values meet on
# any UNIQUE key, without firing DELETE triggers, so these triggers look at every unique key
# of the guarded tables. tests/test_ledger_triggers.py::test_tapr2_no_replace_through_any_unique_key
# reads the keys from the schema and fails when one is missing here.

from django.db import migrations

DECIDED = "('approved', 'held')"

FROZEN_ONLY = ("mda_extraction", "mda_fieldedit", "mda_choice", "mda_confirmedqty")
"""Rows frozen while their document is approved or held (``mda_allocation``, also frozen,
is append-only below, which guards every row of it)."""

APPEND_ONLY = ("mda_event", "mda_allocation", "mda_decisionsnapshot")
"""Rows never changed or removed, whoever's (0003 refuses their UPDATE and DELETE)."""

UNIQUE_KEYS: dict[str, tuple[tuple[str, ...], ...]] = {
    "mda_extraction": (("id",), ("job_id",), ("document_id", "version")),
    "mda_fieldedit": (("id",),),
    "mda_choice": (("id",),),
    "mda_confirmedqty": (("id",),),
    "mda_event": (("id",),),
    "mda_allocation": (("id",), ("document_id", "line_id")),
    "mda_decisionsnapshot": (("id",), ("document_id",)),
}
"""Every UNIQUE key of these tables (primary key, ``unique=True``, ``OneToOneField``,
``UniqueConstraint``). Compared with ``=``: a NULL meets nothing, as in the unique index."""


def _meets(table: str) -> str:
    """An existing row ``r`` the new values meet on one of the table's unique keys."""
    keys = UNIQUE_KEYS[table]
    return " OR ".join(
        "(" + " AND ".join(f"r.{column} = NEW.{column}" for column in key) + ")" for key in keys
    )


def _refuse(name: str, when: str, table: str, condition: str, message: str) -> tuple[str, str]:
    return (
        name,
        f"CREATE TRIGGER {name} BEFORE {when} ON {table} WHEN {condition} "
        f"BEGIN SELECT RAISE(ABORT, '{message}'); END",
    )


def _triggers() -> list[tuple[str, str]]:
    """(name, CREATE TRIGGER statement) of every trigger, in the order they are made."""
    found: list[tuple[str, str]] = []
    for table in FROZEN_ONLY:
        decided = f"(SELECT status FROM mda_document WHERE id = r.document_id) IN {DECIDED}"
        message = f"{table}: the document is approved or held: REPLACE through a UNIQUE key"
        found.append(
            _refuse(
                f"{table}_frozen_no_replace_insert",
                "INSERT",
                table,
                f"EXISTS (SELECT 1 FROM {table} AS r WHERE ({_meets(table)}) AND {decided})",
                message,
            )
        )
        found.append(
            _refuse(
                f"{table}_frozen_no_replace_update",
                "UPDATE",
                table,
                f"EXISTS (SELECT 1 FROM {table} AS r WHERE ({_meets(table)}) "
                f"AND r.id IS NOT OLD.id AND {decided})",
                message,
            )
        )
    for table in APPEND_ONLY:
        # Their UPDATE is refused whatever it does (0003), so only the INSERT is left.
        found.append(
            _refuse(
                f"{table}_no_replace_by_key",
                "INSERT",
                table,
                f"EXISTS (SELECT 1 FROM {table} AS r WHERE {_meets(table)})",
                f"{table} rows are never changed: REPLACE through a UNIQUE key",
            )
        )
    # The frozen triggers find a document's status by its id: a decided document moved to a
    # free id (and back, inside one transaction) would leave its rows unguarded meanwhile.
    # No column list: SQLite matches ``UPDATE OF`` against the names in SET, so ``SET rowid``
    # (or ``_rowid_``, ``oid``) would change ``id`` without firing an ``UPDATE OF id``.
    found.append(
        _refuse(
            "mda_document_decided_keys_stay",
            "UPDATE",
            "mda_document",
            f"OLD.status IN {DECIDED} AND (NEW.id IS NOT OLD.id OR NEW.seq IS NOT OLD.seq)",
            "an approved or held document keeps its id and seq",
        )
    )
    return found


TRIGGERS = _triggers()


class Migration(migrations.Migration):
    dependencies = (("mda", "0003_approve_ledger"),)

    operations = (
        migrations.RunSQL(
            sql=[statement for _name, statement in TRIGGERS],
            reverse_sql=[f"DROP TRIGGER {name}" for name, _statement in reversed(TRIGGERS)],
        ),
    )
