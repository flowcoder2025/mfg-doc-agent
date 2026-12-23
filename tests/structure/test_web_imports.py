"""The screens import no model and no database module (``tools/repo_rules/web_imports.py``)."""

from pathlib import Path

import pytest

from tools.repo_rules import web_imports
from tools.repo_rules.common import REPO_ROOT


def test_the_repositorys_screens_do_not_reach_the_database() -> None:
    assert web_imports.check_repo(REPO_ROOT) == []


def test_the_repository_check_reads_the_screens(tmp_path: Path) -> None:
    """A pass above means something: the views are among the files read, and the same function
    over a tree with one planted view reports it."""
    assert "mda/web/views.py" in web_imports.web_files(REPO_ROOT)
    planted = tmp_path / "mda" / "web" / "deep"
    planted.mkdir(parents=True)
    (planted / "x.py").write_text("from mda.models import Document\n", encoding="utf-8")
    (tmp_path / "mda" / "jobs.py").write_text("import mda.models\n", encoding="utf-8")
    assert [(v.path, v.line) for v in web_imports.check_repo(tmp_path)] == [
        ("mda/web/deep/x.py", 1)
    ]


# Each planted line next to honest code of the same shape.
PAIRS = [
    ("from mda.models import Document\n", "from mda.screens import review_screen\n"),
    ("from mda import models\n", "from mda import ledger\n"),
    ("from mda import jobs, models as m\n", "from mda import jobs, ledger as m\n"),
    ("import mda.models\n", "import mda.jobs\n"),
    ("import mda.models as rows\n", "import mda.ledger as rows\n"),
    ("import mda\nx = mda.models.Document\n", "import mda.jobs\nx = mda.jobs.upload\n"),
    ("from ..models import Document\n", "from ..labels import named\n"),
    ("from .. import models\n", "from .. import labels\n"),
    ("from django.db import transaction\n", "from django.http import HttpResponse\n"),
    ("import django.db\n", "import django.urls\n"),
    ("from django import db\n", "from django import forms\n"),
    ("from django.db.models import Q\n", "from django.conf import settings\n"),
    ("def f():\n    import django.db as d\n    return d\n", "def f():\n    import json\n"),
    (
        "import importlib\nm = importlib.import_module('mda.models')\n",
        "import importlib\nm = importlib.import_module('mda.screens')\n",
    ),
    (
        "from importlib import import_module\nm = import_module('django.db')\n",
        "from importlib import import_module\nm = import_module('django.urls')\n",
    ),
    ("m = __import__('mda.models')\n", "m = __import__('json')\n"),
    (
        "import importlib\nm = importlib.import_module('.models', 'mda')\n",
        "'''Reads through mda.screens, never mda.models.'''\n# from mda.models import x\n",
    ),
    (
        "import importlib\ndef f(n):\n    return importlib.import_module(n)\n",
        "models = 'mda.models'\ndb = models\nmodels_count = 1\n",
    ),
]


def _check(root: Path, rel: str, source: str) -> list[int]:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    found = web_imports.check_files(root, [rel])
    assert all(v.path == rel for v in found)
    return [v.line for v in found]


@pytest.mark.parametrize(("planted", "honest"), PAIRS)
def test_planted_and_honest(tmp_path: Path, planted: str, honest: str) -> None:
    assert _check(tmp_path, "mda/web/views.py", planted) != []
    assert _check(tmp_path, "mda/web/views.py", honest) == []
    # The same line outside the screens is not this rule's business.
    assert _check(tmp_path, "mda/screens.py", planted) == []
