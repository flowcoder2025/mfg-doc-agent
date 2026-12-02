"""Shared pieces of the external extractor's tests: a recognisable fake key, the
starting configuration, and extractors pointed at a fake provider.

The fake key is assembled at run time so that no file holds a key-shaped value
(``tools/repo_rules/public_safety.py``) and so that searching for it finds only
what a run leaked.
"""

import secrets
from pathlib import Path

import httpx2
import mdcontract
from mdcontract.enums import DocType
from pydantic import JsonValue

from mda.config import installed_sdk_version, model_output_schema
from mda.extract.external import ExternalExtractor, load_prompt
from mda.extract.fake import model_text
from mda.extract.provider_anthropic import AnthropicLayer, RequestSettings, effort_value

FAKE_KEY = "-".join(["mdatest", "fakekey", secrets.token_hex(16)])
MODEL = "claude-opus-5-5"


def external_content(base_url: str, **changes: JsonValue) -> dict[str, JsonValue]:
    """The starting configuration (docs/EXTERNAL.md) with another address and changes."""
    content: dict[str, JsonValue] = {
        "extractor": "external",
        "provider": "anthropic",
        "base_url": base_url,
        "model_id": MODEL,
        "sdk_version": installed_sdk_version(),
        "prompt_version": "v1",
        "max_long_edge": 2296,
        "effort": "medium",
        "max_tokens": 16000,
        "contract_version": mdcontract.__version__,
    }
    content.update(changes)
    return content


def make_extractor(
    base_url: str,
    *,
    transport: httpx2.BaseTransport | None = None,
    call_limit: float = 180.0,
    total_limit: float = 400.0,
    effort: str = "medium",
) -> ExternalExtractor:
    settings = RequestSettings(MODEL, 16000, effort_value(effort))
    layer = AnthropicLayer(FAKE_KEY, base_url, settings, transport=transport)
    return ExternalExtractor(
        layer, load_prompt("v1"), model_output_schema(), call_limit, total_limit
    )


def good_text(page_count: int = 1) -> str:
    """Model text that passes the shape and semantic checks for ``page_count`` pages."""
    return model_text(DocType.DELIVERY_NOTE, page_count, "ext")


def find_key(root: Path) -> list[str]:
    """Every file under ``root`` (relative path) whose bytes contain the fake key."""
    needle = FAKE_KEY.encode("utf-8")
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and needle in path.read_bytes()
    )
