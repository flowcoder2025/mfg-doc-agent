"""Test session setup.

Django is configured once per session. ``MDA_DATA_DIR`` is pointed at a folder
that does not exist, so no test can touch a real data folder by accident: the
default database cannot be opened. Tests that need a database create their own
file under ``tmp_path`` (see ``tests/test_sqlite_settings.py``).
"""

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import django
import pytest
from django.test.utils import setup_test_environment, teardown_test_environment
from hypothesis.configuration import set_hypothesis_home_dir

os.environ["DJANGO_SETTINGS_MODULE"] = "mda.settings"
# A non-default key, so system checks (run by management commands such as
# migrate) pass in tests; tests of mda.E001 switch back to the development key.
os.environ["MDA_SECRET_KEY"] = "test-session-key-not-a-secret"
os.environ.pop("MDA_DEBUG", None)
os.environ["MDA_DATA_DIR"] = str(
    Path(tempfile.gettempdir()) / f"mda-tests-no-default-db-{os.getpid()}" / "missing"
)
# Likewise the cost ledger: a path whose folder does not exist, so no test writes
# the real ledger; tests that need one point MDA_COST_LEDGER under tmp_path. No
# test sees a real key or another ANTHROPIC_* setting of the developer's shell.
os.environ["MDA_COST_LEDGER"] = str(
    Path(tempfile.gettempdir()) / f"mda-tests-no-ledger-{os.getpid()}" / "missing" / "ledger.jsonl"
)
for _name in [name for name in os.environ if name.startswith("ANTHROPIC_")]:
    del os.environ[_name]
django.setup()
# Hypothesis keeps a cache (``.hypothesis/``, which records absolute source paths) in the
# current folder, and its pytest plugin fills it while collecting. Keep it in the temporary
# folder, so no folder walk of the structure checks sees it.
set_hypothesis_home_dir(Path(tempfile.gettempdir()) / "mda-tests-hypothesis")


@pytest.fixture(scope="session", autouse=True)
def _django_test_environment() -> Iterator[None]:
    setup_test_environment()
    yield
    teardown_test_environment()


@pytest.fixture
def app_db(tmp_path: Path) -> Iterator[Path]:
    """A migrated SQLite database and data folder under ``tmp_path``.

    The default connection's file name is pointed at ``<data>/mda.sqlite3`` (the
    path a worker process started with ``MDA_DATA_DIR=<data>`` uses) and
    ``settings.DATA_DIR`` at ``<data>``. Yields the data folder.
    """
    from django.core.management import call_command
    from django.db import connections
    from django.test import override_settings

    data = tmp_path / "data"
    data.mkdir()
    conn = connections["default"]
    conn.close()
    old_name = conn.settings_dict["NAME"]
    conn.settings_dict["NAME"] = str(data / "mda.sqlite3")
    try:
        with override_settings(DATA_DIR=data):
            call_command("migrate", verbosity=0, interactive=False)
            yield data
    finally:
        conn.close()
        conn.settings_dict["NAME"] = old_name
