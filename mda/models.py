"""Document and processing tables (plan 4, "문서와 처리").

This work item creates ``Document``, ``Page``, ``Job``, ``Extraction``,
``FieldEdit``, ``Choice``, ``ConfirmedQty``, ``Event`` and ``EventText``. The
master data tables, ``Allocation``, ``DecisionSnapshot``, ``CostLedger`` and the
triggers come with later work items.

Status, kind and failure values are the contract's enums (``mdcontract.enums``)
stored as their text values. Quantities are decimal text (``docs/CONVENTIONS.md``).
"""

from enum import StrEnum

from django.db import models
from django.utils import timezone
from mdcontract.enums import ChoiceKind, DocStatus, FailureKind, Flow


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


class Event(models.Model):
    """A status transition or action. Holds no text (that is ``EventText``)."""

    ts = models.DateTimeField(default=timezone.now)
    actor = models.CharField(max_length=150)
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="events")
    type = models.CharField(max_length=32, choices=_choices(EventType))
    from_status = models.CharField(
        max_length=16, choices=_choices(DocStatus), null=True, blank=True
    )
    to_status = models.CharField(max_length=16, choices=_choices(DocStatus))


class EventText(models.Model):
    """The reason text of an event."""

    event = models.OneToOneField(Event, on_delete=models.PROTECT, related_name="text")
    text = models.TextField()
