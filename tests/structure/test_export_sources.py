"""The exports reconcile nothing and add nothing up (``tools/repo_rules/export_sources.py``)."""

from pathlib import Path

import pytest

from mda import reconcile, review_inputs
from tools.repo_rules import export_sources
from tools.repo_rules.common import REPO_ROOT


def test_the_repositorys_exports_work_nothing_out_again() -> None:
    assert export_sources.check_repo(REPO_ROOT) == []


def test_the_check_reads_the_exports_and_names_what_there_is(tmp_path: Path) -> None:
    """A pass above means something: the module is there, the banned names exist, and the same
    function over a tree with planted modules reports them and leaves the others alone."""
    found = export_sources.export_files(REPO_ROOT)
    assert "mda/exports.py" in found
    assert "mda/exports_draft.py" in found  # what an outbound row is worked out with
    assert export_sources.check_files(REPO_ROOT, found) == []
    assert reconcile.__name__ == export_sources.BANNED_MODULE
    assert all(hasattr(review_inputs, name) for name in export_sources.BANNED_NAMES)
    (tmp_path / "mda" / "exports").mkdir(parents=True)
    for rel in ("exports.py", "exports_out.py", "exports/deep.py", "screens.py", "exporting.py"):
        (tmp_path / "mda" / rel).write_text("import mda.reconcile\n", encoding="utf-8")
    assert [(v.path, v.line) for v in export_sources.check_repo(tmp_path)] == [
        ("mda/exports.py", 1),
        ("mda/exports/deep.py", 1),
        ("mda/exports_out.py", 1),
    ]


# Each planted source next to honest code of the same shape.
PAIRS = [
    ("import mda.reconcile\n", "import mda.reconcile_inputs\n"),
    ("import mda.reconcile as r\n", "import mda.reconcile_inputs as r\n"),
    ("from mda import reconcile\n", "from mda import reconcile_inputs\n"),
    ("from mda import reconcile as r\n", "from mda import canonical as reconcile\n"),
    ("from . import reconcile\n", "from . import master\n"),
    ("from .reconcile import route_of\n", "from .reconcile_inputs import price_row\n"),
    (
        "from mda.reconcile import RATIONAL_MAX_DIGITS\n",
        "from mda.reconcile_inputs import MasterSnapshot, doc_canonical, parse_po_line\n",
    ),
    (
        "import mda\nx = mda.reconcile.reconcile\n",
        "import mda.jobs\nx = mda.reconcile_inputs.price_row\n",
    ),
    (
        "from mda.review_inputs import allocated_sums\n",
        "from mda.review_inputs import decision_result, doc_inputs, read_snapshot\n",
    ),
    (
        "from mda.review_inputs import po_line_states as s\n",
        "from mda.review_inputs import decision_result as s\n",
    ),
    ("from mda.screens import reconcile_document\n", "from mda.screens import review_screen\n"),
    ("from .review_inputs import reconcile_document\n", "from .review_inputs import doc_inputs\n"),
    (
        "from mda import review_inputs\nx = review_inputs.allocated_sums([])\n",
        "from mda import review_inputs\nx = review_inputs.read_snapshot()\n",
    ),
    (
        "from mda import review_inputs as r\nq = r\nx = q.po_line_states\n",
        "allocated_sums = {}\nx = allocated_sums.get(1)\n",
    ),
    (
        "from mda import review_inputs as r\nx = getattr(r, 'reconcile_document')\n",
        "from mda import review_inputs as r\nx = getattr(r, 'doc_inputs')\n",
    ),
    (
        "from mda.review_inputs import reconcile as r\n",
        "from mda.review_inputs import read_snapshot as r\n",
    ),
    (
        "from mda.review_inputs import ledger_for as f\n",
        "from mda.review_inputs import decision_result as f\n",
    ),
    (
        "from mda.review_inputs import prior_for as p\n",
        "from mda.review_inputs import doc_inputs as p\n",
    ),
    (
        "from mda.review_inputs import review_view as v\n",
        "from mda.review_inputs import result_digest as v\n",
    ),
    (
        "from mda import review_inputs as r\nx = r.reconcile\n",
        "from mda import review_inputs as r\nx = r.decision_result\n",
    ),
    (
        "import mda.review_inputs as r\nx = r.review_view(1).digest\n",
        "import mda.review_inputs as r\nx = r.sqlite_in_transaction()\n",
    ),
    ("from mda.review_inputs import *\n", "from decimal import *\n"),
    ("def f():\n    import mda.reconcile as r\n    return r\n", "def f():\n    import json\n"),
    (
        "import importlib\nm = importlib.import_module('mda.reconcile')\n",
        "import importlib\nm = importlib.import_module('mda.reconcile_inputs')\n",
    ),
    ("m = __import__('mda.reconcile')\n", "m = __import__('json')\n"),
    (
        "import importlib\nm = importlib.import_module('.reconcile', 'mda')\n",
        "'''Never mda.reconcile or allocated_sums.'''\n# from mda import reconcile\n",
    ),
    (
        "import importlib\ndef f(n):\n    return importlib.import_module(n)\n",
        "text = 'mda.reconcile'\nname = 'allocated_sums'\n",
    ),
]


@pytest.mark.parametrize(("planted", "honest"), PAIRS)
def test_planted_and_honest(planted: str, honest: str) -> None:
    def lines(source: str) -> list[int]:
        found = export_sources.check_source(source, "mda/exports.py", current="mda.exports")
        return [violation.line for violation in found]

    assert lines(planted) != []
    assert lines(honest) == []
