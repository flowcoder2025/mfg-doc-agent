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

os.environ["DJANGO_SETTINGS_MODULE"] = "mda.settings"
# A non-default key, so system checks (run by management commands such as
# migrate) pass in tests; tests of mda.E001 switch back to the development key.
os.environ["MDA_SECRET_KEY"] = "test-session-key-not-a-secret"
os.environ.pop("MDA_DEBUG", None)
os.environ["MDA_DATA_DIR"] = str(
    Path(tempfile.gettempdir()) / f"mda-tests-no-default-db-{os.getpid()}" / "missing"
)
django.setup()


@pytest.fixture(scope="session", autouse=True)
def _django_test_environment() -> Iterator[None]:
    setup_test_environment()
    yield
    teardown_test_environment()
