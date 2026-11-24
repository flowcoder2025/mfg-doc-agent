"""Page images and PDFs made in the tests (no stored binary fixtures).

``make_pdf`` writes a small PDF by hand: one page object per size, each with a
content stream that fills a red rectangle (``RECT_STREAM``). With ``user_password`` or
``owner_password`` it adds the standard security handler, revision 2 (40-bit
RC4, PDF 1.7 section 7.6.3, algorithms 2, 3, 4 and 1), and encrypts the content
streams. With only an owner password the file opens without a password but is
still encrypted. The standard library has no RC4, so it is written out below.
"""

import hashlib
import io
import struct

from PIL import Image, ImageDraw

PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
FILE_ID = bytes.fromhex("00112233445566778899aabbccddeeff")
PERMISSIONS = -4
# A red rectangle at x 20..80, y 20..60 points from the bottom-left corner.
RECT_STREAM = b"1 0 0 rg 20 20 60 40 re f"
RECT_INSIDE = (50.0, 40.0)


def image_bytes(
    size: tuple[int, int], image_format: str = "PNG", shade: int = 0, mode: str = "RGB"
) -> bytes:
    """An image with a dark mark whose place depends on ``shade``."""
    image = Image.new(mode, size, "white")
    draw = ImageDraw.Draw(image)
    # A distinct mark position for every shade below 97 * 97.
    x = 5 + shade % 97
    y = 5 + (shade // 97) % 97
    draw.rectangle((x, y, x + max(5, size[0] // 4), y + max(5, size[1] // 4)), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format=image_format)
    return buffer.getvalue()


def png(size: tuple[int, int] = (800, 1100), shade: int = 0) -> bytes:
    return image_bytes(size, "PNG", shade)


def jpeg(size: tuple[int, int] = (600, 900), shade: int = 0) -> bytes:
    return image_bytes(size, "JPEG", shade)


def rc4(key: bytes, data: bytes) -> bytes:
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


def _padded(password: bytes) -> bytes:
    return (password + PAD)[:32]


def _security(user: bytes, owner: bytes) -> tuple[bytes, bytes, bytes]:
    """(O, U, file key) for revision 2."""
    owner_key = hashlib.md5(_padded(owner or user)).digest()[:5]
    o_entry = rc4(owner_key, _padded(user))
    key = hashlib.md5(_padded(user) + o_entry + struct.pack("<i", PERMISSIONS) + FILE_ID).digest()[
        :5
    ]
    u_entry = rc4(key, PAD)
    return o_entry, u_entry, key


def _object_key(key: bytes, number: int, generation: int = 0) -> bytes:
    material = key + struct.pack("<I", number)[:3] + struct.pack("<I", generation)[:2]
    return hashlib.md5(material).digest()[: len(key) + 5]


def make_pdf(
    sizes: list[tuple[float, float]],
    *,
    user_password: str | None = None,
    owner_password: str | None = None,
) -> bytes:
    """A PDF with one page per (width, height) in points."""
    encrypted = user_password is not None or owner_password is not None
    user = (user_password or "").encode("latin-1")
    owner = (owner_password or "").encode("latin-1")
    o_entry, u_entry, key = _security(user, owner)
    objects: dict[int, bytes] = {}
    page_numbers = [3 + 2 * i for i in range(len(sizes))]
    kids = " ".join(f"{n} 0 R" for n in page_numbers)
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(sizes)} >>".encode()
    for number, (width, height) in zip(page_numbers, sizes, strict=True):
        content_number = number + 1
        objects[number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}]"
            f" /Contents {content_number} 0 R /Resources << >> >>"
        ).encode()
        stream = RECT_STREAM
        if encrypted:
            stream = rc4(_object_key(key, content_number), stream)
        objects[content_number] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )
    encrypt_number = max(objects) + 1
    if encrypted:
        objects[encrypt_number] = (
            f"<< /Filter /Standard /V 1 /R 2 /O <{o_entry.hex()}> /U <{u_entry.hex()}>"
            f" /P {PERMISSIONS} >>"
        ).encode()
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref_at = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for number in range(1, size):
        out += f"{offsets[number]:010d} 00000 n \n".encode()
    trailer = f"<< /Size {size} /Root 1 0 R /ID [<{FILE_ID.hex()}> <{FILE_ID.hex()}>]"
    if encrypted:
        trailer += f" /Encrypt {encrypt_number} 0 R"
    out += f"trailer\n{trailer} >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


A4 = (595.276, 841.89)
A4_LANDSCAPE = (841.89, 595.276)


def png_chunk_types(data: bytes) -> list[str]:
    """Chunk types of a PNG file, in order."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    types: list[str] = []
    at = 8
    while at < len(data):
        (length,) = struct.unpack(">I", data[at : at + 4])
        types.append(data[at + 4 : at + 8].decode("ascii"))
        at += 12 + length
    return types
