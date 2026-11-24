"""Upload checks and page images (plan 5.9, 1 "PDF를 그림으로", "쪽 그림 크기").

An upload is one PDF, or one or more PNG or JPEG images whose name order (code
point order of the names) is the page order. At most ``MAX_UPLOAD_BYTES`` in
total and ``MAX_PAGES`` pages. A PDF with a security handler (a user or an owner
password) and a file that does not open are refused; nothing is stored.

Page images fit the box ``BOX_PORTRAIT`` (``BOX_LANDSCAPE`` for a page wider than
tall):

* a PDF page is rendered with pypdfium2 so that it fits the box exactly (one side
  equals the box, the other at most the box) and stored as PNG. Every pypdfium2
  call runs under one lock in the process;
* an image that fits the box is stored with exactly the uploaded bytes (never
  re-encoded). A larger one is scaled down to fit, in its own format; a JPEG is
  first turned as its EXIF orientation says, and 16-bit greys become 8-bit.

This module touches no database and writes no file.
"""

import io
import threading
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from PIL import Image, UnidentifiedImageError

from mda.digest import page_list_sha256, sha256_hex

BOX_PORTRAIT = (1624, 2296)
BOX_LANDSCAPE = (2296, 1624)
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PAGES = 8
# Pixel limit for an uploaded image before it is decoded (below Pillow's own
# decompression-bomb warning at about 89.5 million pixels).
MAX_IMAGE_PIXELS = 64_000_000
JPEG_QUALITY = 95
IMAGE_FORMATS = ("PNG", "JPEG")
# Pillow's JPEG reader opens an MPO file (several JPEG pictures in one file, from
# cameras and phones) as format "MPO"; it is a JPEG, read as its first picture.
JPEG_FORMATS = frozenset({"JPEG", "MPO"})
EIGHT_BIT_MODES = frozenset({"L", "LA", "RGB", "RGBA", "CMYK"})
SIXTEEN_BIT_MODES = frozenset({"I", "I;16", "I;16B", "I;16L", "I;16N"})
PDF_MAGIC = b"%PDF-"
IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")

_PDFIUM_LOCK = threading.Lock()


class RejectReason(StrEnum):
    NO_FILES = "no_files"
    TOO_LARGE = "too_large"
    TOO_MANY_PAGES = "too_many_pages"
    MIXED_FILES = "mixed_files"
    DUPLICATE_NAMES = "duplicate_names"
    ENCRYPTED_PDF = "encrypted_pdf"
    UNREADABLE = "unreadable"
    NOT_AN_IMAGE = "not_an_image"


class UploadRejected(ValueError):
    def __init__(self, reason: RejectReason, message: str) -> None:
        super().__init__(f"{reason.value}: {message}")
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class UploadFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class PageImage:
    data: bytes
    extension: str
    width: int
    height: int

    @property
    def sha256(self) -> str:
        return sha256_hex(self.data)


@dataclass(frozen=True)
class PreparedUpload:
    pages: tuple[PageImage, ...]
    sha256: str
    original_name: str


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    security_revision: int
    """-1 when the PDF has no security handler."""


def box_for(width: float, height: float) -> tuple[int, int]:
    return BOX_LANDSCAPE if width > height else BOX_PORTRAIT


def fitted_size(width: float, height: float) -> tuple[int, int]:
    """The largest size with the page's aspect ratio that fits its box."""
    box_w, box_h = box_for(width, height)
    if width * box_h >= height * box_w:
        return box_w, max(1, min(box_h, round(height * box_w / width)))
    return max(1, min(box_w, round(width * box_h / height))), box_h


def is_pdf(data: bytes) -> bool:
    """``%PDF-`` in the first 1,024 bytes of a file that is not a PNG or JPEG."""
    if data.startswith(IMAGE_SIGNATURES):
        return False
    return PDF_MAGIC in data[:1024]


def prepare_upload(files: Sequence[UploadFile]) -> PreparedUpload:
    """Check an upload and make its page images. Raises ``UploadRejected``."""
    if not files:
        raise UploadRejected(RejectReason.NO_FILES, "no file")
    total = sum(len(f.data) for f in files)
    if total > MAX_UPLOAD_BYTES:
        raise UploadRejected(RejectReason.TOO_LARGE, f"{total} bytes, more than {MAX_UPLOAD_BYTES}")
    names = [f.name for f in files]
    if len(set(names)) != len(names):
        raise UploadRejected(RejectReason.DUPLICATE_NAMES, "two files have the same name")
    pdfs = [f for f in files if is_pdf(f.data)]
    if pdfs:
        if len(files) != 1:
            raise UploadRejected(RejectReason.MIXED_FILES, "a PDF must be uploaded alone")
        pdf = pdfs[0]
        return PreparedUpload(tuple(render_pdf(pdf.data)), sha256_hex(pdf.data), pdf.name)
    if len(files) > MAX_PAGES:
        raise UploadRejected(
            RejectReason.TOO_MANY_PAGES, f"{len(files)} images, more than {MAX_PAGES}"
        )
    ordered = sorted(files, key=lambda f: f.name)
    pages = tuple(image_page(f) for f in ordered)
    return PreparedUpload(
        pages,
        page_list_sha256([f.data for f in ordered]),
        ", ".join(f.name for f in ordered),
    )


# --- images --------------------------------------------------------------------------


def scalable(image: Image.Image, name: str) -> Image.Image:
    """``image`` in a mode that scales without losing its tones: 8-bit greys and
    colours as they are, bilevel to grey, a palette to colour, 16-bit greys to 8-bit
    (the value divided by 256, not cut at 255). Any other mode is refused."""
    mode = image.mode
    if mode in EIGHT_BIT_MODES:
        return image
    if mode == "1":
        return image.convert("L")
    if mode in ("P", "PA"):
        alpha = mode == "PA" or "transparency" in image.info
        return image.convert("RGBA" if alpha else "RGB")
    if mode in SIXTEEN_BIT_MODES:
        return image.convert("I").point(lambda value: value * (1 / 256)).convert("L")
    raise UploadRejected(RejectReason.UNREADABLE, f"{name}: image mode {mode} is not supported")


# EXIF orientation (tag 0x0112) to the turn that shows the picture upright, as in
# ``PIL.ImageOps.exif_transpose``.
EXIF_ORIENTATION = 0x0112
ORIENTATION_TURNS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def turned(image: Image.Image) -> Image.Image:
    """``image`` turned as its EXIF orientation says. Only the orientation value is
    read; the EXIF block is not written back (a block Pillow cannot write again
    does not stop the upload). An orientation that cannot be read counts as
    upright."""
    try:
        orientation: object = image.getexif().get(EXIF_ORIENTATION)
    except Exception:
        return image
    turn = ORIENTATION_TURNS.get(orientation) if isinstance(orientation, int) else None
    return image if turn is None else image.transpose(turn)


def _encode(image: Image.Image, image_format: str) -> bytes:
    buffer = io.BytesIO()
    if image_format == "JPEG":
        image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    else:
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def image_page(upload: UploadFile) -> PageImage:
    """The page image of one uploaded PNG or JPEG file (MPO counts as JPEG)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(upload.data), formats=IMAGE_FORMATS) as image:
                width, height = image.size
                kind = "JPEG" if image.format in JPEG_FORMATS else "PNG"
                if width * height > MAX_IMAGE_PIXELS:
                    raise UploadRejected(
                        RejectReason.UNREADABLE,
                        f"{upload.name}: {width}x{height} pixels is too many",
                    )
                image.load()
                # The box test does not change when the page turns by 90 degrees, so
                # it is made on the stored size; the bytes of a fitting image stay.
                box_w, box_h = box_for(width, height)
                if width <= box_w and height <= box_h:
                    return PageImage(upload.data, _extension(kind), width, height)
                shown = turned(image) if kind == "JPEG" else image
                target = fitted_size(shown.width, shown.height)
                resized = scalable(shown, upload.name).resize(target, Image.Resampling.LANCZOS)
                return PageImage(_encode(resized, kind), _extension(kind), target[0], target[1])
    except UnidentifiedImageError as error:
        raise UploadRejected(
            RejectReason.NOT_AN_IMAGE, f"{upload.name}: not a PDF, PNG or JPEG file"
        ) from error
    except (
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        if isinstance(error, UploadRejected):
            raise
        raise UploadRejected(
            RejectReason.UNREADABLE, f"{upload.name}: the image does not open"
        ) from error


def _extension(kind: str) -> str:
    return "jpg" if kind == "JPEG" else "png"


# --- PDF -----------------------------------------------------------------------------
# pypdfium2 has no type information. The two protocols below name the few methods
# used here; the values they return are checked at run time.


class _PdfPage(Protocol):
    def get_size(self) -> tuple[float, float]: ...
    def close(self) -> None: ...


class _PdfDocument(Protocol):
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> _PdfPage: ...
    def close(self) -> None: ...


def _open_pdf(data: bytes) -> _PdfDocument:
    try:
        pdf: _PdfDocument = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        if getattr(error, "err_code", None) == pdfium.raw.FPDF_ERR_PASSWORD:
            raise UploadRejected(RejectReason.ENCRYPTED_PDF, "the PDF needs a password") from error
        raise UploadRejected(RejectReason.UNREADABLE, "the PDF does not open") from error
    return pdf


def _int(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise UploadRejected(RejectReason.UNREADABLE, f"unexpected {what} from the PDF library")
    return value


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise UploadRejected(RejectReason.UNREADABLE, f"unexpected {what} from the PDF library")
    return float(value)


def _security_revision(pdf: _PdfDocument) -> int:
    revision: object = pdfium.raw.FPDF_GetSecurityHandlerRevision(pdf)
    return _int(revision, "security handler revision")


def pdf_info(data: bytes) -> PdfInfo:
    """Page count and security handler revision, without rendering or refusing."""
    with _PDFIUM_LOCK:
        pdf = _open_pdf(data)
        try:
            return PdfInfo(len(pdf), _security_revision(pdf))
        finally:
            pdf.close()


def _render_page(pdf: _PdfDocument, index: int) -> Image.Image:
    page = pdf[index]
    try:
        size: object = page.get_size()
        if not isinstance(size, tuple) or len(size) != 2:
            raise UploadRejected(RejectReason.UNREADABLE, "unexpected page size")
        width = _number(size[0], "page width")
        height = _number(size[1], "page height")
        if width <= 0 or height <= 0:
            raise UploadRejected(RejectReason.UNREADABLE, f"page {index + 1} has no area")
        target_w, target_h = fitted_size(width, height)
        bitmap = pdfium.PdfBitmap.new_native(target_w, target_h, pdfium.raw.FPDFBitmap_BGR)
        try:
            bitmap.fill_rect((255, 255, 255, 255), 0, 0, target_w, target_h)
            pdfium.raw.FPDF_RenderPageBitmap(
                bitmap, page, 0, 0, target_w, target_h, 0, pdfium.raw.FPDF_ANNOT
            )
            image: object = bitmap.to_pil()
            if not isinstance(image, Image.Image):
                raise UploadRejected(RejectReason.UNREADABLE, "unexpected bitmap")
            return image.convert("RGB")  # a copy that outlives the bitmap
        finally:
            bitmap.close()
    finally:
        page.close()


def render_pdf(data: bytes) -> list[PageImage]:
    """PNG page images of a PDF, each fitted to its box. Refuses encrypted PDFs."""
    with _PDFIUM_LOCK:
        pdf = _open_pdf(data)
        try:
            if _security_revision(pdf) != -1:
                raise UploadRejected(RejectReason.ENCRYPTED_PDF, "the PDF is encrypted")
            count = len(pdf)
            if count < 1:
                raise UploadRejected(RejectReason.UNREADABLE, "the PDF has no page")
            if count > MAX_PAGES:
                raise UploadRejected(
                    RejectReason.TOO_MANY_PAGES, f"{count} pages, more than {MAX_PAGES}"
                )
            try:
                images = [_render_page(pdf, index) for index in range(count)]
            except pdfium.PdfiumError as error:
                raise UploadRejected(RejectReason.UNREADABLE, "a page does not render") from error
        finally:
            pdf.close()
    pages: list[PageImage] = []
    for image in images:
        box_w, box_h = box_for(image.width, image.height)
        if image.width > box_w or image.height > box_h:
            raise UploadRejected(RejectReason.UNREADABLE, "a rendered page does not fit its box")
        pages.append(PageImage(_encode(image, "PNG"), "png", image.width, image.height))
    return pages
