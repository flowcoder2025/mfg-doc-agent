"""Document and processing tables (plan 4, "문서와 처리"), and the master data
tables (plan 4, "기준 데이터").

WI-007 created ``Document``, ``Page``, ``Job``, ``Extraction``, ``FieldEdit``,
``Choice``, ``ConfirmedQty``, ``Event`` and ``EventText``. WI-010b adds the master
data tables and ``MasterVersion`` (``mda/master.py`` loads and reads them). WI-011 adds
``Allocation`` and ``DecisionSnapshot`` (written by ``mda/ledger.py``), the link from an
``Event`` to the snapshot its approval or hold wrote, and the 4장 triggers
(``mda/migrations/0003_approve_ledger.py``, ``0004_replace_keys.py``; ``docs/LEDGER.md``).
The cost ledger is a file outside the database (K51, ``docs/cost.md``).

Status, kind and failure values are the contract's enums (``mdcontract.enums``)
stored as their text values. Quantities are decimal text (``docs/CONVENTIONS.md``).
"""

from enum import StrEnum

from django.db import models
from django.utils import timezone
from mdcontract.enums import ChoiceKind, DocStatus, FailureKind, Flow, ToleranceKind


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class EventType(StrEnum):
    """What happened to a document. The text of a reason goes to ``EventText``."""

    UPLOADED = "uploaded"
    READ_STARTED = "read_started"
    READ_SUCCEEDED = "read_succeeded"
    READ_FAILED = "read_failed"
    REREAD = "reread"
    APPROVED = "approved"
    HELD = "held"


def _choices(values: type[StrEnum]) -> list[tuple[str, str]]:
    return [(v.value, v.value) for v in values]


ACTIVE_JOB_STATUSES = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


class Document(models.Model):
    """One uploaded document. ``sha256``: the PDF file's hash, or for page images
    ``mda.digest.page_list_sha256`` of the uploaded files in page order."""

    seq = models.PositiveIntegerField(unique=True)
    sha256 = models.CharField(max_length=64)
    original_name = models.TextField()
    page_count = models.PositiveSmallIntegerField()
    flow = models.CharField(max_length=16, choices=_choices(Flow), null=True, blank=True)
    status = models.CharField(max_length=16, choices=_choices(DocStatus))
    row_version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)


class Page(models.Model):
    """A page image exactly as the extractor receives it. ``image_path`` is
    relative to the data folder."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="pages")
    no = models.PositiveSmallIntegerField()
    image_path = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)

    class Meta:
        constraints = (models.UniqueConstraint(fields=("document", "no"), name="page_unique_no"),)


class Job(models.Model):
    """One read of a document. Failed reads stay as rows (plan 4).

    ``attempt`` counts the document's jobs from 1. ``config_id`` is set when a
    worker starts the job. ``raw_response_path`` (relative to the data folder) is
    set whenever the provider's response was stored, for failures too.
    """

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="jobs")
    config_id = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(max_length=16, choices=_choices(JobStatus))
    failure_kind = models.CharField(
        max_length=32, choices=_choices(FailureKind), null=True, blank=True
    )
    failure_detail = models.TextField(blank=True, default="")
    attempt = models.PositiveIntegerField()
    doc_type_hint = models.CharField(max_length=32, null=True, blank=True)
    provider_host = models.CharField(max_length=255, null=True, blank=True)
    model_id = models.CharField(max_length=255, null=True, blank=True)
    request_id = models.CharField(max_length=255, null=True, blank=True)
    usage = models.JSONField(null=True, blank=True)
    raw_response_path = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("document",),
                condition=models.Q(status__in=ACTIVE_JOB_STATUSES),
                name="job_one_active_per_document",
            ),
            models.UniqueConstraint(fields=("document", "attempt"), name="job_unique_attempt"),
        )


class Extraction(models.Model):
    """A stored extraction result. Each successful read adds a new version."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="extractions")
    version = models.PositiveIntegerField()
    job = models.OneToOneField(Job, on_delete=models.PROTECT, related_name="extraction")
    config_id = models.CharField(max_length=128)
    result_json = models.TextField()
    raw_response_path = models.CharField(max_length=255)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("document", "version"), name="extraction_unique_version"
            ),
        )


class FieldEdit(models.Model):
    """A value a person corrected. Append only; the last row for a path wins."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="field_edits")
    extraction_version = models.PositiveIntegerField()
    path = models.CharField(max_length=128)
    value = models.TextField()
    actor = models.CharField(max_length=150)
    at = models.DateTimeField(default=timezone.now)


class Choice(models.Model):
    """A choice a person made. Append only; the last row for (kind, target) wins.
    Only ``doc_type`` choices carry over to a new extraction version."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="choices")
    extraction_version = models.PositiveIntegerField()
    kind = models.CharField(max_length=16, choices=_choices(ChoiceKind))
    target = models.CharField(max_length=64)
    value = models.CharField(max_length=255)
    actor = models.CharField(max_length=150)
    at = models.DateTimeField(default=timezone.now)


class ConfirmedQty(models.Model):
    """A confirmed quantity a person entered (decimal text). Append only."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="confirmed_qtys")
    extraction_version = models.PositiveIntegerField()
    line_id = models.CharField(max_length=32)
    qty = models.CharField(max_length=32)
    actor = models.CharField(max_length=150)
    at = models.DateTimeField(default=timezone.now)


class Allocation(models.Model):
    """What an approval allocated (5.8 step 5): one row per ``links`` entry of the approved
    inbound document, ``qty_base`` in the item's base unit (decimal text, K39). Never
    updated or deleted (a trigger), and ``UNIQUE(document, line_id)``."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="allocations")
    line_id = models.CharField(max_length=32)
    po_line = models.CharField(max_length=255)
    qty_base = models.TextField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("document", "line_id"), name="allocation_unique_line"),
        )


class DecisionSnapshot(models.Model):
    """The reconciliation an approval or a hold computed in its transaction (5.8): the
    contract's ``ReconcileResult`` as JSON and its digest. Both are null for a document
    held after a failed read (K26: no result). An approved or held document is read from
    here and never reconciled again. One per document; never updated or deleted."""

    document = models.OneToOneField(Document, on_delete=models.PROTECT, related_name="decision")
    result_json = models.TextField(null=True, blank=True)
    digest = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)


class Event(models.Model):
    """A status transition or action. Holds no text (that is ``EventText``).

    ``snapshot``: for an approval or a hold, the ``DecisionSnapshot`` written in the same
    transaction (5.7: "사건에는 승인 때의 review_reasons 목록이 함께 남는다"; the list is the
    snapshot's ``summary.review_reasons``)."""

    ts = models.DateTimeField(default=timezone.now)
    actor = models.CharField(max_length=150)
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="events")
    type = models.CharField(max_length=32, choices=_choices(EventType))
    from_status = models.CharField(
        max_length=16, choices=_choices(DocStatus), null=True, blank=True
    )
    to_status = models.CharField(max_length=16, choices=_choices(DocStatus))
    snapshot = models.ForeignKey(
        DecisionSnapshot,
        on_delete=models.PROTECT,
        related_name="events",
        null=True,
        blank=True,
    )


class EventText(models.Model):
    """The reason text of an event."""

    event = models.OneToOneField(Event, on_delete=models.PROTECT, related_name="text")
    text = models.TextField()


# --- master data (plan 4 "기준 데이터"; RULES.md 4) ----------------------------------
#
# One table per ``mdcontract.world`` shape, with the contract's natural keys as text
# (a partner by ``biz_no``, an item by ``code``), so the tables read back into the same
# ``WorldFile``. Rows are written once, by ``mda.master.load_master`` into an empty
# database, and not changed afterwards; ``MasterVersion`` holds the content hash, which
# ``mda.master.master_snapshot`` checks on every read. The unique constraints are the
# K29 keys that hold no null (``Tolerance`` keys may be null; ``WorldFile`` checks those).
# Numbers are decimal text.


class MasterVersion(models.Model):
    """The loaded master data's content hash (plan 4 ``master_version``): the SHA-256 of
    the canonical content of ``MasterSnapshot`` (``mda.reconcile_inputs``), the same value
    as ``input_hashes.master`` of every reconciliation over it. One row."""

    sha256 = models.CharField(max_length=64)
    loaded_at = models.DateTimeField(default=timezone.now)


class Company(models.Model):
    """Our company. One row."""

    biz_no = models.CharField(max_length=10)
    name = models.TextField()


class Partner(models.Model):
    biz_no = models.CharField(max_length=10, unique=True)
    name = models.TextField()
    is_customer = models.BooleanField()
    is_supplier = models.BooleanField()


class Item(models.Model):
    code = models.TextField(unique=True)
    name = models.TextField()
    spec = models.TextField(blank=True)
    base_unit = models.TextField()


class PackConversion(models.Model):
    """``per_base``: base units in one ``unit`` of ``item``."""

    item = models.TextField()
    unit = models.TextField()
    per_base = models.TextField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("item", "unit"), name="pack_conversion_unique"),
        )


class UnitAlias(models.Model):
    """Written unit (``raw``) to unit."""

    raw = models.TextField(unique=True)
    unit = models.TextField()


class ItemAlias(models.Model):
    """A partner's item code and our item code."""

    partner = models.CharField(max_length=10)
    partner_code = models.TextField()
    item = models.TextField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("partner", "partner_code"), name="item_alias_unique"),
        )


class PriceList(models.Model):
    """A customer price list row; both ends of the period are included."""

    partner = models.CharField(max_length=10)
    item = models.TextField()
    unit = models.TextField()
    unit_price = models.TextField()
    valid_from = models.DateField()
    valid_to = models.DateField()


class PurchaseOrder(models.Model):
    number = models.TextField(unique=True)
    partner = models.CharField(max_length=10)
    order_date = models.DateField()
    closed = models.BooleanField()


class PurchaseOrderLine(models.Model):
    """``initial_received_qty`` is in the line's ``unit`` (K39)."""

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    item = models.TextField()
    unit = models.TextField()
    qty = models.TextField()
    unit_price = models.TextField()
    due_date = models.DateField(null=True, blank=True)
    initial_received_qty = models.TextField()

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("order", "line_no"), name="po_line_unique_no"),
        )


class Tolerance(models.Model):
    """``partner`` and ``item`` may be null; one of ``pct`` and ``abs`` may be."""

    kind = models.CharField(max_length=8, choices=_choices(ToleranceKind))
    partner = models.CharField(max_length=10, null=True, blank=True)
    item = models.TextField(null=True, blank=True)
    pct = models.TextField(null=True, blank=True)
    abs = models.TextField(null=True, blank=True)
