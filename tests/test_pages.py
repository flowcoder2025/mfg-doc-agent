"""Uploads and page images (plan 5.9; T-JOB 1 and the page half of T-JOB 6).

The PDFs and images are made in the tests (``tests/samples.py``). Rendered and
resized output is checked by size and kind, not by hash: encoders may differ
between platforms.
"""

import io
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image

from mda.digest import page_list_sha256, sha256_hex
from mda.jobs import upload
from mda.models import Document, Event, Job, Page
from mda.pages import (
    BOX_LANDSCAPE,
    BOX_PORTRAIT,
    MAX_PAGES,
    MAX_UPLOAD_BYTES,
    RejectReason,
    UploadFile,
    UploadRejected,
    fitted_size,
    pdf_info,
    prepare_upload,
)
from tests.samples import (
    A4,
    A4_LANDSCAPE,
    RECT_INSIDE,
    image_bytes,
    jpeg,
    make_pdf,
    png,
    png_chunk_types,
)


def _size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        return image.size


def _format(data: bytes) -> str | None:
    with Image.open(io.BytesIO(data)) as image:
        return image.format


# --- T-JOB 1: refused uploads leave no document ---------------------------------------


def _refused_uploads() -> list[tuple[str, list[UploadFile], RejectReason]]:
    return [
        (
            "pdf with a user password",
            [UploadFile("a.pdf", make_pdf([A4], user_password="secret", owner_password="o"))],
            RejectReason.ENCRYPTED_PDF,
        ),
        (
            "pdf with only an owner password",
            [UploadFile("a.pdf", make_pdf([A4], owner_password="o"))],
            RejectReason.ENCRYPTED_PDF,
        ),
        ("nine-page pdf", [UploadFile("a.pdf", make_pdf([A4] * 9))], RejectReason.TOO_MANY_PAGES),
        (
            "nine images",
            [UploadFile(f"p{i}.png", png((100, 140), i)) for i in range(1, 10)],
            RejectReason.TOO_MANY_PAGES,
        ),
        (
            "more than 20 MB",
            [UploadFile("big.png", b"\0" * (MAX_UPLOAD_BYTES + 1))],
            RejectReason.TOO_LARGE,
        ),
        (
            "more than 20 MB in two files",
            [
                UploadFile("a.png", png()),
                UploadFile("b.png", b"\0" * (MAX_UPLOAD_BYTES - len(png()) + 1)),
            ],
            RejectReason.TOO_LARGE,
        ),
        ("text file", [UploadFile("notes.txt", b"hello, not a page")], RejectReason.NOT_AN_IMAGE),
        (
            "gif image",
            [UploadFile("a.gif", image_bytes((50, 50), "GIF", mode="P"))],
            RejectReason.NOT_AN_IMAGE,
        ),
        ("truncated png", [UploadFile("a.png", png()[:400])], RejectReason.UNREADABLE),
        ("broken pdf", [UploadFile("a.pdf", b"%PDF-1.4\nnothing here")], RejectReason.UNREADABLE),
        (
            "pdf with an image",
            [UploadFile("a.pdf", make_pdf([A4])), UploadFile("b.png", png())],
            RejectReason.MIXED_FILES,
        ),
        (
            "same name twice",
            [UploadFile("a.png", png()), UploadFile("a.png", png(shade=3))],
            RejectReason.DUPLICATE_NAMES,
        ),
        ("nothing", [], RejectReason.NO_FILES),
    ]


@pytest.mark.parametrize(
    ("label", "files", "reason"), _refused_uploads(), ids=[c[0] for c in _refused_uploads()]
)
def test_t_job_1_refused_upload_creates_nothing(
    app_db: Path, label: str, files: list[UploadFile], reason: RejectReason
) -> None:
    with pytest.raises(UploadRejected) as caught:
        upload(files, actor="tester")
    assert caught.value.reason is reason, label
    assert Document.objects.count() == 0
    assert Page.objects.count() == 0
    assert Job.objects.count() == 0
    assert Event.objects.count() == 0
    pages_dir = app_db / "pages"
    assert not pages_dir.exists() or not any(pages_dir.rglob("*"))


def test_encrypted_samples_are_well_formed() -> None:
    # The owner-only sample opens without a password: it is refused for its
    # security handler, not because it is broken.
    info = pdf_info(make_pdf([A4, A4], owner_password="o"))
    assert (info.page_count, info.security_revision) == (2, 2)
    assert pdf_info(make_pdf([A4])).security_revision == -1


def test_limits_are_inclusive() -> None:
    assert len(prepare_upload([UploadFile("a.pdf", make_pdf([A4] * MAX_PAGES))]).pages) == 8
    files = [UploadFile(f"p{i}.png", png((80, 100), i)) for i in range(1, MAX_PAGES + 1)]
    assert len(prepare_upload(files).pages) == 8


# --- page images ----------------------------------------------------------------------


def test_t_job_6_images_in_the_box_keep_their_bytes() -> None:
    first = png((800, 1100), 1)
    second = jpeg((600, 900), 2)
    exact = png(BOX_PORTRAIT, 3)
    landscape = png(BOX_LANDSCAPE, 4)
    files = [
        UploadFile("c.png", exact),
        UploadFile("a.png", first),
        UploadFile("b.jpg", second),
        UploadFile("d.png", landscape),
    ]
    prepared = prepare_upload(files)
    # Name order is page order; every page is the uploaded file byte for byte.
    assert [p.data for p in prepared.pages] == [first, second, exact, landscape]
    assert [p.extension for p in prepared.pages] == ["png", "jpg", "png", "png"]
    assert prepared.sha256 == page_list_sha256([first, second, exact, landscape])
    assert prepared.original_name == "a.png, b.jpg, c.png, d.png"


def test_single_image_document_hash_is_the_page_list_hash() -> None:
    data = png()
    prepared = prepare_upload([UploadFile("one.png", data)])
    assert prepared.sha256 == page_list_sha256([data])
    assert prepared.sha256 != sha256_hex(data)


@pytest.mark.parametrize(
    ("size", "image_format", "fitted"),
    [
        ((2000, 3000), "PNG", (1531, 2296)),
        ((1625, 2296), "PNG", (1624, 2295)),
        ((3000, 2000), "JPEG", (2296, 1531)),
        ((1000, 2604), "JPEG", (882, 2296)),
    ],
)
def test_images_larger_than_the_box_are_scaled_down(
    size: tuple[int, int], image_format: str, fitted: tuple[int, int]
) -> None:
    data = image_bytes(size, image_format)
    page = prepare_upload([UploadFile("big", data)]).pages[0]
    assert page.data != data
    assert _size(page.data) == fitted == (page.width, page.height)
    assert _format(page.data) == image_format
    box = BOX_LANDSCAPE if size[0] > size[1] else BOX_PORTRAIT
    assert fitted[0] <= box[0]
    assert fitted[1] <= box[1]


def test_palette_png_is_scaled_in_colour() -> None:
    data = image_bytes((2000, 3000), "PNG", mode="P")
    page = prepare_upload([UploadFile("p.png", data)]).pages[0]
    assert _size(page.data) == (1531, 2296)


@pytest.mark.parametrize(
    ("sizes", "boxes"),
    [
        ([A4], [BOX_PORTRAIT]),
        ([A4_LANDSCAPE], [BOX_LANDSCAPE]),
        (
            [A4, A4_LANDSCAPE, (612, 792), (100, 100)],
            [BOX_PORTRAIT, BOX_LANDSCAPE] + [BOX_PORTRAIT] * 2,
        ),
    ],
)
def test_pdf_pages_are_rendered_to_fit_the_box(
    sizes: list[tuple[float, float]], boxes: list[tuple[int, int]]
) -> None:
    prepared = prepare_upload([UploadFile("doc.pdf", make_pdf(sizes))])
    assert len(prepared.pages) == len(sizes)
    for page, (width, height), box in zip(prepared.pages, sizes, boxes, strict=True):
        assert _format(page.data) == "PNG"
        assert _size(page.data) == (page.width, page.height) == fitted_size(width, height)
        assert page.width <= box[0]
        assert page.height <= box[1]
        assert page.width == box[0] or page.height == box[1]
        # Pixels only: no text, time or other metadata chunk in the page image.
        assert set(png_chunk_types(page.data)) <= {"IHDR", "IDAT", "IEND"}


def test_a4_fits_without_the_extra_pixel() -> None:
    # A4 is a little taller than the box ratio: 1623 x 2296, never 1625 wide.
    assert fitted_size(*A4) == (1623, 2296)
    assert fitted_size(*A4_LANDSCAPE) == (2296, 1623)
    assert fitted_size(612, 792) == (1624, 2102)


def test_pdf_document_hash_is_the_file_hash() -> None:
    data = make_pdf([A4])
    assert prepare_upload([UploadFile("doc.pdf", data)]).sha256 == sha256_hex(data)


def test_upload_stores_pages_and_queues_a_job(app_db: Path) -> None:
    first = png((800, 1100), 1)
    second = png((800, 1100), 2)
    document = upload([UploadFile("2.png", second), UploadFile("1.png", first)], actor="tester")
    assert document.status == "queued"
    assert document.seq == 1
    assert document.page_count == 2
    pages = list(Page.objects.filter(document=document).order_by("no"))
    assert [(app_db / p.image_path).read_bytes() for p in pages] == [first, second]
    assert [p.sha256 for p in pages] == [sha256_hex(first), sha256_hex(second)]
    job = Job.objects.get(document=document)
    assert (job.status, job.attempt, job.config_id) == ("queued", 1, "")
    event = Event.objects.get(document=document)
    assert (event.type, event.from_status, event.to_status, event.actor) == (
        "uploaded",
        None,
        "queued",
        "tester",
    )
    assert upload([UploadFile("x.png", first)], actor="tester").seq == 2


def test_an_image_mentioning_pdf_is_still_an_image() -> None:
    data = png()
    # A PNG text chunk that holds the PDF marker near the start of the file.
    chunk_data = b"Comment\0%PDF-1.4"
    chunk = (
        struct.pack(">I", len(chunk_data))
        + b"tEXt"
        + chunk_data
        + struct.pack(">I", zlib.crc32(b"tEXt" + chunk_data))
    )
    marked = data[:33] + chunk + data[33:]
    page = prepare_upload([UploadFile("m.png", marked)]).pages[0]
    assert page.data == marked


@pytest.mark.parametrize("size", [A4, A4_LANDSCAPE, (612, 792)])
def test_pdf_pages_show_what_the_page_draws(size: tuple[float, float]) -> None:
    # The red rectangle lands where the page puts it, in red (not blue, flipped
    # or blank), and the rest of the page is white.
    page = prepare_upload([UploadFile("doc.pdf", make_pdf([size]))]).pages[0]
    scale = page.width / size[0]
    x, y = RECT_INSIDE
    with Image.open(io.BytesIO(page.data)) as image:
        rgb = image.convert("RGB")
        inside = rgb.getpixel((round(x * scale), round(page.height - y * scale)))
        far = rgb.getpixel((page.width - 10, 10))
        mirrored = rgb.getpixel((round(x * scale), round(y * scale)))
    assert inside == (255, 0, 0)
    assert far == (255, 255, 255)
    assert mirrored == (255, 255, 255)
