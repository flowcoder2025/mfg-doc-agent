"""Check the SQLite settings on a real file database (plan 1 "DB", plan 9).

Each test builds a connection from a copy of the configured ``default``
database settings, with only ``NAME`` moved to a file under ``tmp_path``. The
negative controls change one option and show that the behavior changes, so the
positive results come from the setting and not from SQLite defaults.
"""

import copy
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.db import connections, transaction
from django.db.backends.base.base import BaseDatabaseWrapper
from django.http import HttpRequest, HttpResponse
from django.test import Client, override_settings
from django.urls import URLPattern, path

PROBE = "sqlite_probe"

Execute = Callable[[str, object, bool, dict[str, object]], object]


@contextmanager
def probe_connection(
    db_path: Path,
    *,
    alias: str = PROBE,
    drop_options: tuple[str, ...] = (),
    atomic_requests: bool | None = None,
) -> Iterator[BaseDatabaseWrapper]:
    """Register a connection alias that copies the configured default settings."""
    cfg = copy.deepcopy(connections.settings["default"])
    cfg["NAME"] = db_path
    cfg["OPTIONS"] = {k: v for k, v in cfg["OPTIONS"].items() if k not in drop_options}
    if atomic_requests is not None:
        cfg["ATOMIC_REQUESTS"] = atomic_requests
    connections.settings[alias] = cfg
    try:
        yield connections[alias]
    finally:
        connections[alias].close()
        del connections[alias]
        del connections.settings[alias]


@contextmanager
def recorded_sql(conn: BaseDatabaseWrapper) -> Iterator[list[str]]:
    statements: list[str] = []

    def recorder(
        execute: Execute, sql: str, params: object, many: bool, context: dict[str, object]
    ) -> object:
        statements.append(sql)
        return execute(sql, params, many, context)

    with conn.execute_wrapper(recorder):
        yield statements


def make_table(conn: BaseDatabaseWrapper) -> None:
    with conn.cursor() as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS probe_t (v INTEGER)")


def other_writer(db_path: Path) -> sqlite3.Connection:
    """A second, independent connection that fails at once instead of waiting."""
    return sqlite3.connect(db_path, timeout=0, isolation_level=None)


def test_settings_values() -> None:
    db = settings.DATABASES["default"]
    assert db["ENGINE"] == "django.db.backends.sqlite3"
    assert db["ATOMIC_REQUESTS"] is False
    options = db["OPTIONS"]
    assert isinstance(options, dict)
    assert options["transaction_mode"] == "IMMEDIATE"
    assert "journal_mode=WAL" in options["init_command"]
    # A busy writer waits instead of failing at once (seconds).
    assert isinstance(options["timeout"], int)
    assert options["timeout"] > 0


def test_journal_mode_is_wal(tmp_path: Path) -> None:
    db_path = tmp_path / "wal.sqlite3"
    with probe_connection(db_path) as conn:
        make_table(conn)
        with conn.cursor() as cur:
            cur.execute("PRAGMA journal_mode")
            row = cur.fetchone()
        assert row is not None
        assert row[0] == "wal"
    # WAL is a property of the file: a plain connection that sets nothing sees it.
    plain = sqlite3.connect(db_path)
    try:
        assert plain.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    finally:
        plain.close()


def test_journal_mode_control_without_init_command(tmp_path: Path) -> None:
    db_path = tmp_path / "control.sqlite3"
    with probe_connection(db_path, drop_options=("init_command",)) as conn:
        make_table(conn)
        with conn.cursor() as cur:
            cur.execute("PRAGMA journal_mode")
            row = cur.fetchone()
        assert row is not None
        assert row[0] == "delete"


def test_atomic_sends_begin_immediate(tmp_path: Path) -> None:
    with probe_connection(tmp_path / "imm.sqlite3") as conn:
        make_table(conn)
        with recorded_sql(conn) as statements, transaction.atomic(using=PROBE):
            pass
    begins = [s for s in statements if s.upper().startswith("BEGIN")]
    assert begins == ["BEGIN IMMEDIATE"]


def test_atomic_takes_write_lock_before_any_write(tmp_path: Path) -> None:
    db_path = tmp_path / "lock.sqlite3"
    with probe_connection(db_path) as conn:
        make_table(conn)
        other = other_writer(db_path)
        try:
            # No statement runs inside the atomic block before the second write.
            with (
                transaction.atomic(using=PROBE),
                pytest.raises(sqlite3.OperationalError, match="locked"),
            ):
                other.execute("INSERT INTO probe_t VALUES (1)")
            # After commit the second connection can write.
            other.execute("INSERT INTO probe_t VALUES (2)")
        finally:
            other.close()


def test_lock_control_without_transaction_mode(tmp_path: Path) -> None:
    """Without the option Django sends a deferred BEGIN and takes no lock."""
    db_path = tmp_path / "deferred.sqlite3"
    with probe_connection(db_path, drop_options=("transaction_mode",)) as conn:
        make_table(conn)
        other = other_writer(db_path)
        try:
            with recorded_sql(conn) as statements, transaction.atomic(using=PROBE):
                other.execute("INSERT INTO probe_t VALUES (1)")
        finally:
            other.close()
    begins = [s for s in statements if s.upper().startswith("BEGIN")]
    assert begins == ["BEGIN"]


@login_not_required
def _atomic_state_view(request: HttpRequest) -> HttpResponse:
    states = ",".join(
        f"{alias}={int(connections[alias].in_atomic_block)}"
        for alias in sorted(connections.settings)
    )
    return HttpResponse(states)


urlpatterns: list[URLPattern] = [path("atomic-state/", _atomic_state_view)]


@override_settings(ROOT_URLCONF=__name__)
def test_requests_are_not_wrapped_in_a_transaction(tmp_path: Path) -> None:
    with probe_connection(tmp_path / "req.sqlite3"):
        body = Client().get("/atomic-state/").content.decode()
    assert f"{PROBE}=0" in body
    assert "default=0" in body


@override_settings(ROOT_URLCONF=__name__)
def test_request_transaction_control_with_atomic_requests(tmp_path: Path) -> None:
    with probe_connection(tmp_path / "req_on.sqlite3", atomic_requests=True):
        body = Client().get("/atomic-state/").content.decode()
    assert f"{PROBE}=1" in body
