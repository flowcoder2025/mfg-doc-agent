"""A given result (``--oracle``) leaves the records a real read leaves (brief 3.2: "문서의
상태 전이와 Extraction 판은 실제 읽기와 같게"): the same page images and the same result,
read once by ``GivenResult`` and once by the fake extractor, each on a new database. The
records are compared without generated ids, times and the provider's fields."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connections
from django.test import override_settings
from pydantic import JsonValue

from mda.digest import page_list_sha256
from mda.extract import ExtractOptions, Extractor, Success
from mda.extract.fake import FakeExtractor, FakeOutcome
from mda.jobs import data_dir, run_pending, upload, worker_lock
from mda.models import Document, Event, Extraction, Job, Page
from mda.pages import UploadFile
from mda.run_case import GivenResult
from tests.case_builders import FAKE, page


@contextmanager
def new_database(folder: Path) -> Iterator[None]:
    """A migrated database and data folder in ``folder`` (as the ``app_db`` fixture)."""
    folder.mkdir()
    conn = connections["default"]
    conn.close()
    old_name = conn.settings_dict["NAME"]
    conn.settings_dict["NAME"] = str(folder / "mda.sqlite3")
    try:
        with override_settings(DATA_DIR=folder):
            call_command("migrate", verbosity=0, interactive=False)
            yield
    finally:
        conn.close()
        conn.settings_dict["NAME"] = old_name


def read_and_record(pages: list[bytes], extractor: Extractor) -> dict[str, JsonValue]:
    document = upload(
        [UploadFile(f"p{n}.png", data) for n, data in enumerate(pages, 1)], actor="tester"
    )
    with worker_lock() as lock:
        run_pending(lock, extractor, FAKE)
    document = Document.objects.get(pk=document.pk)
    return {
        "document": [
            document.seq,
            document.sha256,
            document.original_name,
            document.page_count,
            document.flow,
            document.status,
            document.row_version,
        ],
        "pages": [[p.no, p.sha256] for p in Page.objects.filter(document=document).order_by("no")],
        "jobs": [
            [j.status, j.attempt, j.failure_kind, j.failure_detail, j.config_id, j.doc_type_hint]
            for j in Job.objects.filter(document=document).order_by("id")
        ],
        "extractions": [
            [
                e.version,
                e.config_id,
                e.result_json,
                e.raw_response_path,
                (data_dir() / e.raw_response_path).read_bytes().hex(),
            ]
            for e in Extraction.objects.filter(document=document).order_by("version")
        ],
        "events": [
            [e.actor, e.type, e.from_status, e.to_status]
            for e in Event.objects.filter(document=document).order_by("id")
        ],
    }


@pytest.mark.parametrize("outcome", [FakeOutcome.SUCCESS, FakeOutcome.OTHER])
def test_a_given_result_leaves_the_records_of_a_read(tmp_path: Path, outcome: FakeOutcome) -> None:
    pages = [page(1), page(2)]
    answer = FakeExtractor(outcome).extract(pages, ExtractOptions(None, 2296))
    assert isinstance(answer, Success)
    with new_database(tmp_path / "read"):
        read = read_and_record(pages, FakeExtractor(outcome))
    with new_database(tmp_path / "given"):
        given = read_and_record(
            pages, GivenResult(answer.result, answer.raw_response, page_list_sha256(pages))
        )
    assert given == read
    status = "not_target" if outcome is FakeOutcome.OTHER else "review"
    assert read["events"] == [
        ["tester", "uploaded", None, "queued"],
        ["worker", "read_started", "queued", "reading"],
        ["worker", "read_succeeded", "reading", status],
    ]
