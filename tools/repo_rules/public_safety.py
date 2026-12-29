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
* the em dash character (U+2014), which the project's documents do not use,
* addresses of accounts on code, model and blog hosts (``ACCOUNT_ADDRESSES``),
  unless the name is in that host's list of organisations (``ORGANISATIONS``),
* mail addresses, unless the domain is reserved for documentation and tests
  (``RESERVED_DOMAIN``); the user part of a URL is not one.

The patterns are written so that this module's own source does not match them,
and the tests build their planted values at run time. The first four rules read
every file. The last two leave out the third-party license texts (the folder
``LICENSE_TEXTS`` but for its ``README.md``), which are kept to the letter and name
their authors.
"""

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType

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

# A host name starts here: not in the middle of a longer one (api.<host>, not-<host>).
_HOST = r"(?<![A-Za-z0-9.-])(?:www\.|m\.)?"
_SLASH = r"(?:\\?/)+"  # also as JSON may write it, with a backslash
# Without the full stop that ends a sentence. ASCII, so a Korean particle ends the name.
_ACCOUNT = r"(?P<name>[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)"
_AT = r"(?:@|%40)+"
_PORT_OR_COLON = rf"(?:(?::\d+)?{_SLASH}|:(?!\d+(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])))"

GITHUB, GITLAB, HUGGING_FACE, BLOG = "GitHub", "GitLab", "Hugging Face", "blog"
ACCOUNT_ADDRESSES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (site, re.compile(pattern, re.IGNORECASE))
    for site, pattern in (
        # git@<host>:<name>/<repository> as well, but not a port alone.
        (
            GITHUB,
            rf"(?:{_HOST}(?:gist\.)?github\.com"
            r"|(?<![A-Za-z0-9.-])(?:raw|gist)\.githubusercontent\.com)"
            rf"{_PORT_OR_COLON}{_ACCOUNT}",
        ),
        (GITHUB, r"(?<![A-Za-z0-9_-])(?P<name>[A-Za-z0-9_-]+)\.github\.io(?![A-Za-z0-9-])"),
        (GITLAB, rf"{_HOST}gitlab\.com{_PORT_OR_COLON}{_ACCOUNT}"),
        (
            HUGGING_FACE,
            rf"{_HOST}(?:huggingface|hf)\.co(?::\d+)?{_SLASH}"
            rf"(?:(?:datasets|spaces){_SLASH})?+{_ACCOUNT}",
        ),
        (
            BLOG,
            r"(?<![A-Za-z0-9_-])(?!(?:www|api)\.)(?P<name>[A-Za-z0-9_-]+)"
            r"\.(?:wordpress|tistory|blogspot|medium)\.com(?![A-Za-z0-9-])",
        ),
        (BLOG, rf"{_HOST}blog\.naver\.com{_SLASH}{_ACCOUNT}"),
        (BLOG, rf"{_HOST}(?:medium\.com|velog\.io|brunch\.co\.kr){_SLASH}{_AT}{_ACCOUNT}"),
    )
)
# The accounts that are organisations, by host: a name on one host says nothing about the
# same name on another. Hugging Face: its organisation API knew both on 2026-12-29.
ORGANISATIONS: Mapping[str, frozenset[str]] = MappingProxyType(
    {HUGGING_FACE: frozenset({"google", "mlx-community"})}
)

# The first alternative takes the user part of a URL (https://<user>@<host>) out of the way.
# The second starts at the start of a word only: the time stays linear in the line's length.
MAIL_ADDRESS = re.compile(
    r":(?:\\?/){2}[^\s/\\?#@\"'`<>(),]*@"
    r"|(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@"
    # An image for a dense screen: <name>@2x.png.
    r"(?!(?i:\d+x\.(?:png|jpe?g|webp|gif|svg|avif))(?![A-Za-z0-9-]|\.[A-Za-z0-9]))"
    r"(?P<domain>(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})"
)
# RFC 2606 and RFC 6761.
RESERVED_DOMAIN = re.compile(
    r"(?:.+\.)?(?:example|invalid|test|localhost|example\.(?:com|net|org))", re.IGNORECASE
)

LICENSE_TEXTS = "THIRD_PARTY_LICENSES/"

RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (LOCAL_PATH, "absolute local path"),
    (PRIVATE_IPV4, "private network address"),
    (KEY_LIKE, "key-like value"),
    (EM_DASH, "em dash (U+2014)"),
)


def _names_an_account(line: str) -> bool:
    return any(
        found["name"].lower() not in ORGANISATIONS.get(site, frozenset())
        for site, pattern in ACCOUNT_ADDRESSES
        for found in pattern.finditer(line)
    )


def _has_mail_address(line: str) -> bool:
    domains = (found["domain"] for found in MAIL_ADDRESS.finditer(line))
    return any(domain and not RESERVED_DOMAIN.fullmatch(domain) for domain in domains)


def check_text(text: str, rel: str = "<string>") -> list[Violation]:
    found: list[Violation] = []
    license_text = rel.startswith(LICENSE_TEXTS) and rel != f"{LICENSE_TEXTS}README.md"
    for lineno, line in enumerate(text.splitlines(), start=1):
        for pattern, reason in RULES:
            if pattern.search(line):
                found.append(Violation(rel, lineno, reason))
        if license_text:
            continue
        if _names_an_account(line):
            found.append(Violation(rel, lineno, "account address, not a listed organisation"))
        if _has_mail_address(line):
            found.append(Violation(rel, lineno, "mail address"))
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
