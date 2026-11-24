"""SHA-256 helpers shared by uploads, page images and the replay store.

``page_list_sha256`` is the one definition of "the hash of a list of page
images" (docs/REPLAY.md): the SHA-256 of the pages' raw 32-byte SHA-256
digests concatenated in page order, as lowercase hex. The replay extractor uses
it as its lookup key, and an upload of image files uses it (on the uploaded
bytes) as the document hash.
"""

import hashlib
import re
from collections.abc import Sequence

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def page_list_sha256(pages: Sequence[bytes]) -> str:
    joined = b"".join(hashlib.sha256(page).digest() for page in pages)
    return hashlib.sha256(joined).hexdigest()


def is_sha256_hex(text: str) -> bool:
    """Exactly 64 lowercase hexadecimal digits."""
    return _SHA256_HEX.fullmatch(text) is not None
