"""reconcile.py stays pure: an allowlist of imports, directly and through the
modules it imports."""

import textwrap
from pathlib import Path

import pytest

from tools.repo_rules import reconcile_purity
from tools.repo_rules.common import REPO_ROOT


def test_repository_reconcile_is_pure() -> None:
    assert reconcile_purity.check(REPO_ROOT) == []


def test_repository_closure_is_walked() -> None:
    walked = reconcile_purity.closure(REPO_ROOT)
    assert "mda/reconcile.py" in walked
    assert "mda/__init__.py" in walked  # parent package runs on import


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")
    return tmp_path


BASE = {"mda/__init__.py": "", "mda/normalize.py": "X = 1\n"}

DIRECT = [
    # database and Django in any form
    "import sqlite3",
    "from django.db import models",
    "from django.apps import apps\nM = apps.get_model('mda', 'PurchaseOrder')",
    "from django.core.cache import cache",
    "from django.contrib.auth.models import User",
    "from django.shortcuts import get_object_or_404",
    "from django.conf import settings",
    "from django.utils import timezone",
    # clock, on any receiver
    "import time",
    "from datetime import date\ndef late(due: date) -> bool:\n    return due < due.today()",
    "import datetime\nD = datetime.date\nx = D.today()",
    "from datetime import datetime\nx = datetime.now()",
    "from datetime import datetime as dt\nx = dt.utcnow()",
    "from datetime import date\nf = date.today",
    # randomness, network, processes, environment
    "import random",
    "import secrets",
    "import uuid",
    "from uuid import UUID",
    "import socket",
    "import smtplib",
    "import ftplib",
    "import xmlrpc.client",
    "import asyncio",
    "import subprocess",
    "import urllib.request",
    "from http import HTTPStatus",
    "import requests",
    "import httpx",
    "import anthropic",
    "import os",
    "from os import environ",
    "import pathlib",
    # dynamic code and per-process values
    "import importlib\nm = importlib.import_module('mda.normalize')",
    "m = __import__('json')",
    "x = hash('a')",
    "x = id(object())",
    "with open('f') as f:\n    pass",
    "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from django.db import models\n",
    # pydantic: only the listed names (Codex 1)
    "from pydantic.v1 import parse_file_as",
    "from pydantic import v1",
    "import pydantic.v1",
    "import pydantic\nx = pydantic.v1.parse_file_as",
    "from pydantic import FilePath",
    "from pydantic import ImportString",
    "from pydantic import PastDate",
    "from pydantic.deprecated.tools import parse_obj_as",
    "from pydantic import BaseModel\nclass M(BaseModel):\n    a: int\nm = M.parse_file('x.json')",
    "x = getattr(date, 'today')()",
]


@pytest.mark.parametrize("source", DIRECT)
def test_direct_planted_is_caught(tmp_path: Path, source: str) -> None:
    root = _tree(tmp_path, {**BASE, "mda/reconcile.py": source + "\n"})
    assert reconcile_purity.check(root), source


ALLOWED = [
    "from datetime import date, timedelta\nd = date(2026, 1, 1) + timedelta(days=1)",
    "from datetime import date\nd = date.fromisoformat('2026-01-01')",
    "from fractions import Fraction\nx = Fraction(1, 3)",
    "from decimal import Decimal\nx = Decimal('1.5')",
    "from enum import Enum\nclass R(Enum):\n    MATCH = 'match'",
    "import hashlib, json\nd = hashlib.sha256(json.dumps({}, sort_keys=True).encode()).hexdigest()",
    "from collections import defaultdict\nfrom itertools import chain\nimport functools",
    "from typing import assert_never",
    "from pydantic import BaseModel",
    "from pydantic import BaseModel, ConfigDict, Field, model_validator, TypeAdapter",
    "from pydantic import BaseModel\nM = BaseModel\nm = M.model_validate_json('1')",
    "import pydantic\nclass M(pydantic.BaseModel):\n    a: int",
    "def late(as_of: int, due: int) -> bool:\n    return due < as_of",
    "from mda import normalize",
    "from . import normalize",
    "def f(time: int, random: int) -> int:\n    return time + random",
]


@pytest.mark.parametrize("source", ALLOWED)
def test_allowed_sources_pass(tmp_path: Path, source: str) -> None:
    root = _tree(tmp_path, {**BASE, "mda/reconcile.py": source + "\n"})
    assert reconcile_purity.check(root) == [], source


def test_pure_validator_passes_and_file_types_fail(tmp_path: Path) -> None:
    """Codex final-review R4: a validator comparing two input fields uses only
    pure pydantic types and passes; file and clock types stay outside."""
    validator = """
        from pydantic import BaseModel, ValidationInfo, field_validator


        class Quantity(BaseModel):
            max_qty: int
            qty: int

            @field_validator("qty")
            @classmethod
            def within_limit(cls, value: int, info: ValidationInfo) -> int:
                maximum = info.data.get("max_qty")
                if isinstance(maximum, int) and value > maximum:
                    raise ValueError("quantity exceeds maximum")
                return value
    """
    root = _tree(tmp_path, {**BASE, "mda/reconcile.py": validator})
    assert reconcile_purity.check(root) == []
    for line in ["from pydantic import FilePath", "from pydantic import FutureDate"]:
        (root / "mda" / "reconcile.py").write_text(line + "\n", encoding="utf-8")
        assert reconcile_purity.check(root), line


def test_review_reproduction(tmp_path: Path) -> None:
    """R4: Django lookups, an instance clock call and a contract kept under
    src/ (which the walk cannot find)."""
    root = _tree(
        tmp_path,
        {
            "mda/__init__.py": "",
            "mda/reconcile.py": """
                from datetime import date
                from django.apps import apps
                from django.core.cache import cache
                from mdcontract.models import Thing

                def late(due: date) -> bool:
                    return due < due.today()

                def remaining(number: str) -> int:
                    order = apps.get_model("mda", "PurchaseOrder").objects.get(number=number)
                    return int(order.remaining) + int(cache.get(number, 0))
            """,
            "vendor/contract/src/mdcontract/__init__.py": "",
            "vendor/contract/src/mdcontract/models.py": "import random\nThing = random.random()\n",
        },
    )
    messages = [v.message for v in reconcile_purity.check(root)]
    assert any("django.apps" in m for m in messages)
    assert any("django.core.cache" in m for m in messages)
    assert any(".today" in m for m in messages)
    assert any("cannot find repository module mdcontract.models" in m for m in messages)


def test_transitive_import_is_caught(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "mda/reconcile.py": "from mda.normalize import X\n",
            "mda/normalize.py": "from mda import helpers\nX = 1\n",
            "mda/helpers.py": "import time\n",
        },
    )
    found = reconcile_purity.check(root)
    assert len(found) == 1
    assert found[0].path == "mda/helpers.py"
    assert "mda/reconcile.py -> mda/normalize.py -> mda/helpers.py" in found[0].message


def test_relative_import_is_followed(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "mda/reconcile.py": "from . import rules\n",
            "mda/rules/__init__.py": "from .r1 import f\n",
            "mda/rules/r1.py": "import random\n\nN = random.randint(1, 2)\n",
        },
    )
    found = reconcile_purity.check(root)
    assert any(v.path == "mda/rules/r1.py" for v in found)


def test_parent_package_init_is_checked(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"mda/__init__.py": "import socket\n", "mda/reconcile.py": "X = 1\n"})
    found = reconcile_purity.check(root)
    assert [v.path for v in found] == ["mda/__init__.py"]


def test_vendored_contract_is_followed(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "mda/reconcile.py": "from mdcontract.models import Thing\n",
            "vendor/contract/mdcontract/__init__.py": "",
            "vendor/contract/mdcontract/models.py": "from pydantic import BaseModel\nimport uuid\n",
        },
    )
    found = reconcile_purity.check(root)
    assert [v.path for v in found] == ["vendor/contract/mdcontract/models.py"]


def test_unresolved_internal_module_is_a_violation(tmp_path: Path) -> None:
    root = _tree(tmp_path, {**BASE, "mda/reconcile.py": "import mda.missing\n"})
    assert any("cannot find" in v.message for v in reconcile_purity.check(root))


def test_import_cycle_terminates(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "mda/reconcile.py": "from mda import a\n",
            "mda/a.py": "from mda import b\n",
            "mda/b.py": "from mda import a\n",
        },
    )
    assert reconcile_purity.check(root) == []


def test_vendored_contract_closure_from_its_package() -> None:
    """The walk follows into the real vendored contract: importing anything from
    mdcontract runs mdcontract/__init__.py, which pulls in these modules."""
    walked = reconcile_purity.closure(REPO_ROOT, "vendor/contract/mdcontract/__init__.py")
    assert "vendor/contract/mdcontract/enums.py" in walked
    assert "vendor/contract/mdcontract/run.py" in walked
    # File reading lives in layout.py, which the package import does not reach.
    assert "vendor/contract/mdcontract/layout.py" not in walked


def test_reconcile_may_import_contract_enums(tmp_path: Path) -> None:
    """A reconcile that imports the contract's enums and shapes stays pure: the
    import closure of mdcontract is inside the allowlist."""
    root = _tree(
        tmp_path,
        {
            "mda/__init__.py": "",
            "mda/reconcile.py": (
                "from mdcontract.enums import RuleResult, SummaryState\n"
                "from mdcontract.extraction import ExtractionResult\n"
                "from mdcontract.reconcile_result import ReconcileResult\n"
            ),
        },
    )
    roots = [root, REPO_ROOT / "vendor" / "contract"]
    assert reconcile_purity.check(root, search_roots=roots) == []
