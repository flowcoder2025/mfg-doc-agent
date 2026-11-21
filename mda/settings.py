"""Django settings for mda.

Paths and secrets come from environment variables. Nothing here may contain a
machine-specific path, host name or key, because the repository is meant to be
publishable.

Environment variables:
    MDA_DATA_DIR       folder for the SQLite file and other runtime data, an
                       absolute path. Defaults to ``var/`` inside the
                       repository (git-ignored).
    MDA_SECRET_KEY     Django secret key. The default is an obviously fake
                       development value, accepted only with MDA_DEBUG=1: the
                       system check ``mda.E001`` (``mda/apps.py``) stops
                       ``runserver``, ``migrate`` and the other management
                       commands otherwise.
    MDA_DEBUG          "1" turns on Django debug mode. Off by default.
    MDA_ALLOWED_HOSTS  comma separated host names. Defaults to local hosts.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    raw = os.environ.get("MDA_DATA_DIR", "")
    if not raw:
        return BASE_DIR / "var"
    path = Path(raw)
    if not path.is_absolute():
        raise ImproperlyConfigured("MDA_DATA_DIR must be an absolute path")
    return path


DATA_DIR = _data_dir()

DEV_SECRET_KEY = "dev-only-insecure-placeholder-not-a-real-secret-key-0000"
SECRET_KEY = os.environ.get("MDA_SECRET_KEY", "") or DEV_SECRET_KEY
DEBUG = os.environ.get("MDA_DEBUG", "") == "1"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("MDA_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "mda",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "mda.urls"

# One SQLite file in WAL mode. Write transactions start with BEGIN IMMEDIATE so
# the write lock is taken when the transaction opens, not at the first write.
# Request-wide transactions stay off: transactions are opened explicitly and
# kept short. See docs/STACK.md for how this is verified.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "mda.sqlite3",
        "ATOMIC_REQUESTS": False,
        "OPTIONS": {
            "init_command": "PRAGMA journal_mode=WAL;",
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "ko-kr"
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
USE_TZ = True
