"""Page images as an extractor sends them: the image-size knob (plan 5.10).

The pack's pages fit a 1,624 x 2,296 px box (2,296 x 1,624 for a page wider than
tall). The knob is ``ExtractOptions.max_long_edge`` (the configuration's
``max_long_edge``): the box keeps the pack box's shape, its long edge is the knob
and its short edge is ``max_long_edge * 1624 // 2296``. The starting value 2,296
gives the pack box itself; 1,624 gives the half-area box 1,148 x 1,624.

A page that fits the box is sent with exactly the bytes the extractor received.
A larger page is scaled down once, with Pillow's Lanczos filter, to the largest
size with its aspect ratio that fits the box (one side equal to the box), and
saved in its own format: PNG, or JPEG at quality 95 after turning it as its EXIF
orientation says (as ``mda.pages`` does for uploads). The scaled bytes exist only
in the request: the replay key, the stored page and its hash are made from the
bytes the extractor received.

The media type comes from the bytes (PNG or JPEG signature), never from a name.
"""

import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from mda.pages import IMAGE_FORMATS, JPEG_FORMATS, JPEG_QUALITY, UploadRejected, scalable, turned

PACK_SHORT_EDGE = 1624
PACK_LONG_EDGE = 2296
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"
PNG_TYPE = "image/png"
JPEG_TYPE = "image/jpeg"
JPEG_MODES = frozenset({"L", "RGB", "CMYK"})


class PageImageError(ValueError):
    """A page image that cannot be sent (not a PNG or JPEG, or it does not open)."""


@dataclass(frozen=True, slots=True)
class SentImage:
    """One page as it goes into a request."""

    data: bytes
    media_type: str
    width: int
    height: int
    scaled: bool


def box_for(max_long_edge: int, width: int, height: int) -> tuple[int, int]:
    """The box for a page of ``width`` x ``height`` under the knob ``max_long_edge``."""
    short = max(1, max_long_edge * PACK_SHORT_EDGE // PACK_LONG_EDGE)
    return (max_long_edge, short) if width > height else (short, max_long_edge)


def fitted(width: int, height: int, box: tuple[int, int]) -> tuple[int, int]:
    """The largest size with the page's aspect ratio inside ``box`` (one side equal
    to the box's), for a page larger than the box."""
    box_w, box_h = box
    if width * box_h >= height * box_w:
        return box_w, max(1, min(box_h, round(height * box_w / width)))
    return max(1, min(box_w, round(width * box_h / height))), box_h


def media_type_of(data: bytes) -> str:
    if data.startswith(PNG_SIGNATURE):
        return PNG_TYPE
    if data.startswith(JPEG_SIGNATURE):
        return JPEG_TYPE
    raise PageImageError("not a PNG or JPEG image")


def fit_page(data: bytes, max_long_edge: int) -> SentImage:
    """``data`` as it is when it fits the box for ``max_long_edge``, otherwise scaled
    down to fit. Raises ``PageImageError``."""
    if max_long_edge < 1:
        raise PageImageError("max_long_edge must be positive")
    media_type = media_type_of(data)
    try:
        with Image.open(io.BytesIO(data), formats=IMAGE_FORMATS) as image:
            width, height = image.size
            box_w, box_h = box_for(max_long_edge, width, height)
            if width <= box_w and height <= box_h:
                return SentImage(data, media_type, width, height, scaled=False)
            image.load()
            jpeg = image.format in JPEG_FORMATS
            shown = turned(image) if jpeg else image
            target = fitted(shown.width, shown.height, box_for(max_long_edge, *shown.size))
            resized = scalable(shown, "page").resize(target, Image.Resampling.LANCZOS)
    except UploadRejected as error:
        raise PageImageError(str(error)) from error
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise PageImageError(f"the image does not open: {type(error).__name__}") from error
    buffer = io.BytesIO()
    if jpeg:
        if resized.mode not in JPEG_MODES:
            resized = resized.convert("RGB")
        resized.save(buffer, format="JPEG", quality=JPEG_QUALITY)
        return SentImage(buffer.getvalue(), JPEG_TYPE, target[0], target[1], scaled=True)
    resized.save(buffer, format="PNG")
    return SentImage(buffer.getvalue(), PNG_TYPE, target[0], target[1], scaled=True)
