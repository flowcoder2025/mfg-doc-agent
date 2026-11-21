"""Nothing machine-specific or secret in a repository that is meant to be
published (plan 2, "two repositories ready for publication").

Every file of the repository that reads as UTF-8 text is scanned (git's tracked
and untracked files, or the folder walk where there is no git):

* absolute local paths: macOS home folders and mounted volumes, Linux home
  folders, Windows user folders, with or without anything after the name, and
  for names in any script (``LOCAL_PATH``); a path inside a URL is not one,
* private network addresses: 10/8, 172.16/12, 192.168/16 and the 100.64/10
  carrier-grade NAT range (``PRIVATE_IPV4``),
* key-like values: Anthropic and OpenAI keys, GitHub tokens, AWS access key ids,
  Slack tokens, Hugging Face tokens, Google API keys, PEM private keys
  (``KEY_LIKE``),
* the em dash character (U+2014), which the project's documents do not use.

The patterns are written so that this module's own source does not match them,
and the tests build their planted values at run time, so no file is excluded.
"""

import re
from collections.abc import Iterable
from pathlib import Path

from tools.repo_rules.common import Violation, read_text, repo_files

_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"

_NAME = r"[^\s/\\\"'`<>:]+"
LOCAL_PATH = re.compile(
    rf"(?<![\w.-])/(?:User[s]|Volume[s]|hom[e])/{_NAME}"
    rf"|\b[A-Za-z]:\\{{1,2}}User[s]\\{{1,2}}{_NAME}"  # one or two backslashes (escaped in source)
)
PRIVATE_IPV4 = re.compile(
    r"(?<![\d.])(?:"
    rf"10\.{_OCTET}\.{_OCTET}\.{_OCTET}"
    rf"|172\.(?:1[6-9]|2\d|3[01])\.{_OCTET}\.{_OCTET}"
    rf"|192\.168\.{_OCTET}\.{_OCTET}"
    rf"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.{_OCTET}\.{_OCTET}"
    r")(?![\d.])"
)
KEY_LIKE = re.compile(
    r"\bs[k]-ant-[A-Za-z0-9_-]{8,}"
    r"|\bs[k]-(?:proj-)?[A-Za-z0-9]{20,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bgithub_pa[t]_[A-Za-z0-9_]{20,}"
    r"|\bAKI[A][0-9A-Z]{16}\b"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\bh[f]_[A-Za-z0-9]{30,}"
    r"|\bAIz[a][0-9A-Za-z_-]{35}"
    r"|-----BEGI[N] [A-Z ]*PRIVATE KEY-----"
)
EM_DASH = re.compile(r"\u2014")

RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (LOCAL_PATH, "absolute local path"),
    (PRIVATE_IPV4, "private network address"),
    (KEY_LIKE, "key-like value"),
    (EM_DASH, "em dash (U+2014)"),
)


def check_text(text: str, rel: str = "<string>") -> list[Violation]:
    found: list[Violation] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for pattern, reason in RULES:
            if pattern.search(line):
                found.append(Violation(rel, lineno, reason))
    return found


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        found.extend(check_text(rel, rel))  # the path itself
        text = read_text(root / rel)
        if text is not None:
            found.extend(check_text(text, rel))
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
