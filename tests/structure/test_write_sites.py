"""Where a document's status and the decision rows are written
(``tools/repo_rules/write_sites.py``): the repository passes, honest code passes, planted
writes are caught, and what the check does not see is written down as it is."""

from pathlib import Path

import pytest

from tools.repo_rules import write_sites
from tools.repo_rules.common import REPO_ROOT, Violation

VIEWS = "mda/web/views.py"
IMPORTS = (
    "from mda import models\nfrom mda.models import Allocation, DecisionSnapshot, Document, Job\n"
)


def _check(tmp_path: Path, rel: str, source: str) -> list[Violation]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return write_sites.check_files(tmp_path, [rel])


def _rules(found: list[Violation]) -> set[str]:
    """Which rules the messages are of; each says which function to call instead."""
    rules: set[str] = set()
    for violation in found:
        assert "call mda.ledger.approve or hold" in violation.message
        rules.add("W2" if violation.message == write_sites.ROW_ADVICE else "W1")
    return rules


def test_repository_writes_status_and_rows_only_in_their_places() -> None:
    assert write_sites.check_repo(REPO_ROOT) == []


def test_the_repository_run_reads_the_places_the_rules_are_about() -> None:
    assert {"mda/ledger.py", "mda/jobs.py"} <= set(write_sites.files_read(REPO_ROOT))


@pytest.mark.parametrize(
    ("source", "rule"),
    [("document.status = 'held'\n", "W1"), ("document.allocations.create()\n", "W2")],
)
def test_the_repository_run_catches_a_planted_file(tmp_path: Path, source: str, rule: str) -> None:
    for rel, text in {VIEWS: source, "mda/ledger.py": source, "tests/x.py": source}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    found = write_sites.check_repo(tmp_path)
    assert [(v.path, v.line) for v in found] == [(VIEWS, 1)]
    assert _rules(found) == {rule}


def test_the_rules_have_something_to_find_in_the_repository() -> None:
    """The allowed places do what the rules are about, so a pass means something."""
    ledger = (REPO_ROOT / "mda/ledger.py").read_text(encoding="utf-8")
    jobs = (REPO_ROOT / "mda/jobs.py").read_text(encoding="utf-8")
    assert _rules(write_sites.check_source(ledger, VIEWS)) == {"W1", "W2"}
    assert _rules(write_sites.check_source(ledger, "mda/jobs.py")) == {"W2"}
    assert _rules(write_sites.check_source(jobs, VIEWS)) == {"W1"}


HONEST = [
    # Reading the status and the rows.
    pytest.param("rows = Document.objects.filter(status='review')", id="filter"),
    pytest.param("rows = Document.objects.exclude(status='held').count()", id="exclude"),
    pytest.param("s = document.status\nok = document.status == 'review'", id="read-attribute"),
    pytest.param("s = Document.objects.values_list('status', flat=True)", id="values-list"),
    pytest.param("s = Document.objects.only('status').order_by('status')", id="only-order-by"),
    pytest.param("s = getattr(document, 'status')", id="getattr"),
    pytest.param("rows = Allocation.objects.order_by('id').values_list('po_line')", id="rows-read"),
    pytest.param(
        "s = DecisionSnapshot.objects.filter(document=d).first()\n"
        "t = DecisionSnapshot.objects.get(document=d)",
        id="snapshot-read",
    ),
    pytest.param("rows = document.allocations.all()\nn = rows.count()", id="relation-read"),
    pytest.param(
        "def f(s: DecisionSnapshot, rows: list[Allocation]) -> Document | None:\n"
        "    return s.document if isinstance(s, DecisionSnapshot) else None",
        id="annotations",
    ),
    # Writing something else.
    pytest.param(
        "document.row_version += 1\ndocument.save(update_fields=['row_version'])",
        id="save-other-field",
    ),
    pytest.param(
        "Document.objects.filter(status='review').update(flow='inbound')", id="update-other-field"
    ),
    pytest.param("Document.objects.bulk_update(rows, ['flow'])", id="bulk-update-other-field"),
    pytest.param("Job.objects.filter(pk=1).update(status='failed')", id="other-model-update"),
    pytest.param("Job.objects.create(status='queued')\nJob(status='x')", id="other-model-create"),
    pytest.param("Job.objects.bulk_update(rows, ['status'])", id="other-model-bulk-update"),
    pytest.param(
        "Job.objects.get(pk=1).save(update_fields=['status'])", id="other-model-update-fields"
    ),
    pytest.param(
        "Document.objects.get_or_create({'flow': 'inbound'}, seq=1)",
        id="positional-defaults-other-field",
    ),
    pytest.param(
        "Document.objects.get(pk=1).jobs.create(status='queued')", id="other-model-relation"
    ),
    # HTTP answers.
    pytest.param("r = HttpResponse(status=403)", id="http-response"),
    pytest.param("r = render(request, 'x.html', {}, status=409)", id="render"),
    pytest.param("r = JsonResponse({'status': 'ok'}, status=400)", id="json-response"),
    pytest.param("ok = response.status_code == 200\nresponse.status_code = 404", id="status-code"),
    # A screen's own values.
    pytest.param(
        "@dataclass(frozen=True)\nclass Row:\n    status: str\n    label: str = ''\n"
        "row = Row(status=document.status)\nother = replace(row, status='x')",
        id="dataclass",
    ),
    pytest.param(
        "class Refused(Exception):\n    def __init__(self, status: int) -> None:\n"
        "        self.status = status\n        self.code: int = status\n"
        "        setattr(self, 'status', status)",
        id="own-attribute",
    ),
    pytest.param(
        "c = {'status': document.status}\nc['status'] = 'x'\nc.update({'status': 'y'})\n"
        "d = dict(status='z')\ns = c.get('status')",
        id="dict",
    ),
    pytest.param("status = 'x'\nstatus += 'y'\nfor status in DocStatus: ...", id="local-name"),
    pytest.param("allocations.append(1)\npage.allocations.update({'a': 1})", id="own-allocations"),
    pytest.param("h.update(b'status')\nform.save()\npath.delete()", id="unrelated-methods"),
    # Words, not statements.
    pytest.param(
        "def f() -> None:\n    '''UPDATE mda_document SET status; INSERT INTO mda_allocation'''\n"
        "    # document.status = 'held'\n",
        id="docstring-and-comment",
    ),
    pytest.param("label = 'update the status of a document'", id="prose"),
    pytest.param("cursor.execute('SELECT status FROM mda_document')", id="sql-select"),
    pytest.param(
        "cursor.execute(\"UPDATE mda_document SET flow = 'x', seq = 1 WHERE status = 'review'\")",
        id="sql-status-in-where",
    ),
    pytest.param("cursor.execute(\"UPDATE mda_job SET status = 'x'\")", id="sql-other-table"),
    pytest.param("cursor.execute('SELECT qty_base FROM mda_allocation')", id="sql-rows-select"),
]


@pytest.mark.parametrize("source", HONEST)
def test_honest_code_passes(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, VIEWS, IMPORTS + source + "\n") == []


def test_a_class_of_the_same_name_is_not_the_model(tmp_path: Path) -> None:
    local = "class Allocation: ...\nclass Document: ...\nAllocation()\nDocument(status='x')\n"
    assert _check(tmp_path, VIEWS, local) == []
    imported = "from mda.web.rows import Allocation, Document\nAllocation()\nDocument(status='x')\n"
    assert _check(tmp_path, VIEWS, imported) == []


STATUS_WRITES = [
    pytest.param("document.status = 'held'", id="assign"),
    pytest.param("document.status += 'x'", id="augmented"),
    pytest.param("document.status: str = 'held'", id="annotated"),
    pytest.param("document.status, x = 'held', 1", id="unpacked"),
    pytest.param("for document.status in ('held',): ...", id="for-target"),
    pytest.param("self.document.status = 'held'", id="assign-through-self"),
    pytest.param("Document.objects.get(pk=1).status = 'held'", id="assign-on-call"),
    pytest.param("setattr(document, 'status', 'held')", id="setattr"),
    pytest.param("Document.objects.filter(pk=1).update(status='held')", id="update"),
    pytest.param("models.Document.objects.update(status='held')", id="update-module-alias"),
    pytest.param("Document._base_manager.update(status='held')", id="update-base-manager"),
    pytest.param("rows.update(status='held')", id="update-any-name"),
    pytest.param("rows.update(**{'status': 'held'})", id="update-star-dict"),
    pytest.param("rows.update(**dict(status='held'))", id="update-star-dict-call"),
    pytest.param("async def f():\n    await rows.aupdate(status='held')", id="update-async"),
    pytest.param("Document.objects.create(seq=1, status='held')", id="create"),
    pytest.param("async def f():\n    await Document.objects.acreate(status='x')", id="acreate"),
    pytest.param("Document.objects.create(**{'status': 'held'})", id="create-star-dict"),
    pytest.param("Document.objects.get_or_create(seq=1, status='held')", id="get-or-create"),
    pytest.param(
        "Document.objects.get_or_create(seq=1, defaults={'status': 'held'})",
        id="get-or-create-defaults",
    ),
    pytest.param(
        "Document.objects.update_or_create(seq=1, defaults={'status': 'held'})",
        id="update-or-create-defaults",
    ),
    pytest.param(
        "Document.objects.update_or_create(seq=1, defaults=dict(status='held'))",
        id="update-or-create-dict-call",
    ),
    pytest.param(
        "Document.objects.update_or_create(seq=1, create_defaults={'status': 'held'})",
        id="update-or-create-create-defaults",
    ),
    pytest.param(
        "Document.objects.update_or_create({'status': 'held'}, pk=1)",
        id="update-or-create-positional",
    ),
    pytest.param(
        "Document.objects.update_or_create({}, {'status': 'held'}, pk=1)",
        id="update-or-create-positional-create-defaults",
    ),
    pytest.param(
        "Document.objects.get_or_create({'status': 'held'}, pk=1)", id="get-or-create-positional"
    ),
    pytest.param(
        "Document.objects.update_or_create(pk=1, **{'defaults': {'status': 'held'}})",
        id="update-or-create-star-defaults",
    ),
    pytest.param("Document(seq=1, status='held').save()", id="constructor"),
    pytest.param("Document.objects.bulk_create([Document(status='x')])", id="bulk-create"),
    pytest.param("document.save(update_fields=['status'])", id="save-list"),
    pytest.param("document.save(update_fields=('row_version', 'status'))", id="save-tuple"),
    pytest.param("document.save(update_fields=frozenset({'status'}))", id="save-set"),
    pytest.param("document.save(update_fields=[*base, 'status'])", id="save-extended-list"),
    pytest.param("Document.objects.bulk_update(rows, ['status'])", id="bulk-update"),
    pytest.param("manager.bulk_update(rows, fields=('status',))", id="bulk-update-fields"),
    pytest.param("c.execute(\"UPDATE mda_document SET status = 'held'\")", id="sql-update"),
    pytest.param(
        "c.execute('''update or ignore main.\"mda_document\"\n set seq = 1, \"status\"=%s''')",
        id="sql-update-quoted",
    ),
    pytest.param("c.execute('UPDATE [mda_document] SET [status]=1')", id="sql-update-brackets"),
    pytest.param(
        "c.execute('UPDATE mda_document SET (seq, status) = (1, 2)')", id="sql-update-row-value"
    ),
    pytest.param(
        "c.execute(f\"UPDATE mda_document SET seq = {n}, status = 'held'\")",
        id="sql-update-fstring",
    ),
    pytest.param("c.execute('INSERT INTO mda_document (seq) VALUES (1)')", id="sql-insert"),
    pytest.param("c.execute('REPLACE INTO mda_document VALUES (1)')", id="sql-replace"),
]


@pytest.mark.parametrize("source", STATUS_WRITES)
def test_w1_planted_status_writes_are_caught(tmp_path: Path, source: str) -> None:
    source = IMPORTS + source + "\n"
    assert _rules(_check(tmp_path, VIEWS, source)) == {"W1"}
    for allowed in ("mda/ledger.py", "mda/jobs.py"):
        assert _check(tmp_path, allowed, source) == []


ROW_WRITES = [
    pytest.param("Allocation(line_id='p1-1').save()", id="constructor"),
    pytest.param("DecisionSnapshot(document=d)", id="constructor-snapshot"),
    pytest.param("models.Allocation(line_id='p1-1')", id="constructor-module-alias"),
    pytest.param("from mda.models import Allocation as Row\nRow()", id="constructor-import-alias"),
    pytest.param("import mda.models\nmda.models.Allocation()", id="constructor-dotted"),
    pytest.param("Allocation.objects.create(document=d)", id="create"),
    pytest.param("DecisionSnapshot.objects.create(document=d)", id="create-snapshot"),
    pytest.param("from mda.models import Allocation as R\nR.objects.create()", id="create-alias"),
    pytest.param("Allocation.objects.bulk_create(rows)", id="bulk-create"),
    pytest.param("Allocation.objects.get_or_create(line_id='x')", id="get-or-create"),
    pytest.param("Allocation.objects.update_or_create(line_id='x')", id="update-or-create"),
    pytest.param("async def f():\n    await Allocation.objects.acreate()", id="acreate"),
    pytest.param("Allocation.objects.using('default').create()", id="create-using"),
    pytest.param("Allocation._default_manager.create()", id="create-default-manager"),
    pytest.param("make = Allocation.objects.create", id="create-passed-on"),
    pytest.param("Allocation.objects.filter(pk=1).update(qty_base='1')", id="update"),
    pytest.param("Allocation.objects.bulk_update(rows, ['qty_base'])", id="bulk-update"),
    pytest.param("Allocation.objects.all().delete()", id="delete"),
    pytest.param("DecisionSnapshot.objects.filter(pk=1)[0].delete()", id="delete-indexed"),
    pytest.param(
        "async def f():\n    (await Allocation.objects.afirst()).delete()", id="delete-awaited"
    ),
    pytest.param("document.allocations.create(line_id='x')", id="relation-create"),
    pytest.param("document.allocations.bulk_create(rows)", id="relation-bulk-create"),
    pytest.param("Document.objects.get(pk=1).allocations.create()", id="relation-on-call"),
    pytest.param("document.allocations.all().delete()", id="relation-delete"),
    pytest.param("c.execute('INSERT INTO mda_allocation VALUES (1)')", id="sql-insert"),
    pytest.param(
        "c.execute('insert or replace into \"mda_decisionsnapshot\" values (1)')", id="sql-replace"
    ),
    pytest.param(
        "c.execute('INSERT OR IGNORE INTO mda_allocation VALUES (1)')", id="sql-insert-or-ignore"
    ),
    pytest.param("c.execute(\"UPDATE mda_allocation SET qty_base = '1'\")", id="sql-update"),
    pytest.param("c.execute(f'DELETE FROM mda_allocation WHERE id = {n}')", id="sql-delete"),
]


@pytest.mark.parametrize("source", ROW_WRITES)
def test_w2_planted_row_writes_are_caught(tmp_path: Path, source: str) -> None:
    source = IMPORTS + source + "\n"
    # The job layer writes the status, not these rows.
    for rel in (VIEWS, "mda/jobs.py"):
        assert _rules(_check(tmp_path, rel, source)) == {"W2"}
    assert _check(tmp_path, "mda/ledger.py", source) == []


def test_w2_a_relative_import_is_the_model(tmp_path: Path) -> None:
    source = "from ..models import Allocation as Near\nNear()\n"
    assert _rules(_check(tmp_path, VIEWS, source)) == {"W2"}


BOTH = IMPORTS + "document.status = 'held'\nAllocation()\n"


@pytest.mark.parametrize(
    "rel",
    [
        "mda/web/ledger.py",
        "mda/web/jobs.py",
        "mda/web/migrations/x.py",
        "mda/management/commands/x.py",
        "scripts/x.py",
        "manage.py",
    ],
)
def test_every_other_application_file_is_read(tmp_path: Path, rel: str) -> None:
    assert _rules(_check(tmp_path, rel, BOTH)) == {"W1", "W2"}


@pytest.mark.parametrize(
    "rel", ["mda/migrations/0009_x.py", "tests/test_x.py", "tools/x.py", "vendor/contract/x.py"]
)
def test_migrations_tests_and_tools_are_not_read(tmp_path: Path, rel: str) -> None:
    assert _check(tmp_path, rel, BOTH) == []


def test_in_the_models_module_self_is_a_row(tmp_path: Path) -> None:
    source = (
        "class Allocation(models.Model): ...\n"
        "class Document(models.Model):\n    status = models.CharField()\n"
        "    def hold(self) -> None:\n        self.status = 'held'\n"
        "    def allocate(self) -> None:\n        Allocation.objects.create(document=self)\n"
    )
    found = _check(tmp_path, "mda/models.py", source)
    assert [(v.line, _rules([v])) for v in found] == [(5, {"W1"}), (7, {"W2"})]


@pytest.mark.parametrize(
    "write",
    [
        "cls.objects.filter(pk=1).update(status='held')",
        "model.objects.filter(pk=1).update(status='held')",
        "cls.objects.bulk_update(rows, ['status'])",
    ],
)
def test_in_the_models_module_only_its_classes_are_models(tmp_path: Path, write: str) -> None:
    """A bare name that is no top-level class there is not taken for another model."""
    source = (
        "class Job(models.Model): ...\n"
        "class Document(models.Model):\n    @classmethod\n"
        f"    def hold(cls, model, rows) -> None:\n        {write}\n"
        "Job.objects.update(status='failed')\n"
    )
    found = _check(tmp_path, "mda/models.py", source)
    assert [(v.line, _rules([v])) for v in found] == [(5, {"W1"})]


def test_a_refused_update_says_what_to_write_for_a_dict(tmp_path: Path) -> None:
    (found,) = _check(tmp_path, VIEWS, "context.update(status='x')\n")
    assert 'for a dict, write d["status"] = ...' in found.message


NOT_SEEN = [
    pytest.param("rows = Allocation.objects.all()\nrows.delete()", id="queryset-in-a-name"),
    pytest.param("snapshot.save()", id="row-in-a-name"),
    pytest.param("made = map(Allocation, rows)", id="class-passed-on"),
    pytest.param("manager = Document.objects\nmanager.create(status='x')", id="manager-in-a-name"),
    pytest.param("setattr(document, name, 'held')", id="name-at-run-time"),
    pytest.param("Document.objects.create(**values)", id="values-in-a-name"),
    pytest.param("c.execute(f'DELETE FROM {table}')", id="table-at-run-time"),
    pytest.param(
        "class Shown(Document):\n    def f(self) -> None:\n        self.status = 'held'",
        id="self-in-a-proxy",
    ),
    pytest.param("Document.objects.create(seq=1)", id="create-without-status"),
    pytest.param(
        "def f():\n    from mda.models import Allocation as A\n    A()\n"
        "def g():\n    from mda.web.rows import Allocation as A\n    A()",
        id="name-imported-twice",
    ),
    pytest.param("c.execute('UPDATE mda_document SET /* x */ status = 1')", id="sql-comment"),
    pytest.param(
        "c.execute('UPDATE mda_document SET (seq, (status)) = (1, 2)')", id="sql-own-parentheses"
    ),
    pytest.param("document.__dict__['status'] = 'held'", id="instance-dict"),
    pytest.param("from mda.ledger import Allocation as Again\nAgain()", id="re-export"),
]


@pytest.mark.parametrize("source", NOT_SEEN)
def test_what_the_check_does_not_see(tmp_path: Path, source: str) -> None:
    """The limits listed in the module docstring, as they are: a change that starts to
    catch one of these moves it to the lists above."""
    assert _check(tmp_path, VIEWS, IMPORTS + source + "\n") == []
