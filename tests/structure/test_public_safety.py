"""Nothing machine-specific or secret in the repository. Planted values are
built at run time so that this file itself stays clean."""

import time
from pathlib import Path

import pytest

from tools.repo_rules import public_safety
from tools.repo_rules.common import REPO_ROOT

SLASH = "/"
HOME_MAC = SLASH + "Us" + "ers" + SLASH
VOLUMES = SLASH + "Vol" + "umes" + SLASH
HOME_LINUX = SLASH + "ho" + "me" + SLASH


def test_repository_is_publishable() -> None:
    assert public_safety.check_repo(REPO_ROOT) == []


PLANTED = [
    HOME_MAC + "someone/project/file.py",
    "cd " + VOLUMES + "disk/dev",
    HOME_LINUX + "someone/.cache",
    "host = '" + ".".join(["10", "1", "2", "3"]) + "'",
    "addr " + ".".join(["172", "20", "0", "5"]),
    "addr " + ".".join(["192", "168", "1", "10"]),
    "addr " + ".".join(["100", "100", "7", "8"]),
    "key = '" + "sk" + "-ant-" + "api03" + "x" * 20 + "'",
    "key = " + "sk" + "-" + "A" * 32,
    "token " + "gh" + "p_" + "a" * 36,
    "token " + "github" + "_pat_" + "a" * 30,
    "id " + "AK" + "IA" + "B" * 16,
    "-----" + "BEGIN " + "OPENSSH PRIVATE KEY" + "-----",
    "a " + chr(0x2014) + " b",
    # Codex 6: a home folder without a trailing slash, and a non-ASCII name
    "DATA_DIR=" + HOME_LINUX + "reviewer",
    'root = "' + HOME_LINUX + "\ub9ac\ubdf0\uc5b4" + '"',
    "cd " + HOME_MAC + "someone",
    "C:" + "\\" + "Us" + "ers" + "\\" + "someone" + "\\x",
    "p = 'C:" + "\\\\" + "Us" + "ers" + "\\\\" + "someone'",
    "token " + "h" + "f_" + "a" * 34,
    "file://" + HOME_MAC + "someone/x",
    "file://" + VOLUMES + "disk/x",
    "PATH=/usr/bin:" + HOME_MAC + "someone/bin",
    "key " + "AI" + "za" + "B" * 35,
]


@pytest.mark.parametrize("line", PLANTED)
def test_planted_line_is_caught(line: str) -> None:
    assert public_safety.check_text(line), line


@pytest.mark.parametrize(
    "line",
    [
        "ALLOWED_HOSTS = ['localhost', '127.0.0.1']",
        "version = '6.0.12.20261113'",
        "range 10.2.3",
        "addr " + ".".join(["172", "15", "0", "1"]),
        "addr " + ".".join(["100", "63", "0", "1"]),
        'export PATH="$HOME/.local/bin:$PATH"',
        "a - b, a -- b",
        "the key lives in a secrets folder outside the repository",
        "see https://docs.example.org" + HOME_LINUX + "guide/",
        "mask" + "-ant-" + "colony12345",
        "path=" + HOME_LINUX,
    ],
)
def test_clean_line_passes(line: str) -> None:
    assert public_safety.check_text(line) == [], line


def test_planted_tree(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text("see " + HOME_MAC + "x/y\n", encoding="utf-8")
    (tmp_path / "data.png").write_bytes(b"\x89PNG\0" + HOME_MAC.encode())
    (tmp_path / "ok.py").write_text("X = 1\n", encoding="utf-8")
    found = public_safety.check_repo(tmp_path)
    assert [(v.path, v.line) for v in found] == [("docs/notes.md", 1)]


# --- accounts and mail addresses ---------------------------------------------------------

DOT, AT = ".", "@"
GITHUB = "github" + DOT + "com"
HUGGING_FACE = "huggingface" + DOT + "co"
NAVER = "blog.naver" + DOT + "com"
MEDIUM = "medium" + DOT + "com"
PERSON = "someone-else"

ACCOUNTS = [
    f"https://{GITHUB}/{PERSON}",
    f"https://{GITHUB}/{PERSON}/project/blob/main/x.py#L3",
    f"{GITHUB}/{PERSON}",
    f"www.{GITHUB}/{PERSON}",
    f"https://GitHub{DOT}com/{PERSON}",
    f"see {GITHUB}/{PERSON}.",
    f"(see {GITHUB}/{PERSON})",
    f"[the code](https://{GITHUB}/{PERSON})",
    f"\uc8fc\uc18c\ub294{GITHUB}/{PERSON}\uc785\ub2c8\ub2e4",
    f"git clone git{AT}{GITHUB}:{PERSON}/project.git",
    f"ssh://git{AT}{GITHUB}:22/{PERSON}/project.git",
    f"https:\\/\\/{GITHUB}\\/{PERSON}",
    f"https://gist.{GITHUB}/{PERSON}/0a1b",
    f"https://{GITHUB}:443/{PERSON}",
    f"https:\\/\\/{GITHUB}:443\\/{PERSON}",
    f"https://{HUGGING_FACE}:443/{PERSON}",
    f"https://raw.githubusercontent{DOT}com/{PERSON}/project/main/x",
    f"https://gitlab{DOT}com/{PERSON}",
    f"https://{HUGGING_FACE}/{PERSON}/model",
    f"https://{HUGGING_FACE}/datasets/{PERSON}/x",
    f"https://{HUGGING_FACE}/spaces/{PERSON}/x",
    f"https://hf{DOT}co/{PERSON}/model",
    f"https://{PERSON}.github{DOT}io/page",
    f"see {PERSON}.github{DOT}io.",
    *[f"https://{PERSON}.{host}{DOT}com/1" for host in ("wordpress", "tistory", "blogspot")],
    f"{PERSON}.{MEDIUM}",
    f"https://{NAVER}/{PERSON}/22",
    f"https://m.{NAVER}/{PERSON}",
    f"https://{MEDIUM}/{AT}{PERSON}/title",
    f"https://www.{MEDIUM}/{AT}{PERSON}",
    f"https://velog{DOT}io/{AT}{PERSON}",
    f"https://brunch{DOT}co.kr/{AT}{PERSON}/1",
    # A listed name counts on its own host only, and only as the whole name.
    f"https://{GITHUB}/google/x",
    f"https://gitlab{DOT}com/mlx-community",
    f"https://google.github{DOT}io/x",
    f"https://{HUGGING_FACE}/google-{PERSON}",
    f"https://{HUGGING_FACE}/google.{PERSON}",
    f"https://{HUGGING_FACE}/datasets/{PERSON}/google",
    f"https://{HUGGING_FACE}/google/x and https://{HUGGING_FACE}/{PERSON}/x",
]
NOT_ACCOUNTS = [
    f"https://{HUGGING_FACE}/google/gemma",
    f"https://{HUGGING_FACE}/mlx-community/model/tree/main",
    f"https://{HUGGING_FACE}/datasets/google/x",
    f"https://{HUGGING_FACE.upper()}/Google/x",
    f"see {HUGGING_FACE}/google.",
    f"([card](https://{HUGGING_FACE}/mlx-community))",
    f"https://{GITHUB}/<name>/<repository>",
    f"https://{GITHUB}",
    f"https://{GITHUB}/ is a host",
    f"{GITHUB}:443, {GITHUB}:443/ and {GITHUB}:443.",
    f"https://api.{MEDIUM}/v1, https://api.wordpress{DOT}com/rest",
    f"https://api.{GITHUB}/rate_limit",
    f"https://docs.{GITHUB}/en/actions",
    f"https://{MEDIUM}/topic, https://www.{MEDIUM}/",
    f"https://www.tistory{DOT}com",
    f"https://{PERSON}.github{DOT}iox/",
    "uses: actions/checkout@v7 # .github/workflows/ci.yml",
    "import huggingface_hub  # huggingface-hub 2.4.0",
]
MAILS = [
    f"mail {PERSON}{AT}mail{DOT}com",
    f"<{PERSON}{AT}mail{DOT}com>",
    f"mailto:some.one+tag{AT}sub.mail{DOT}co.kr.",
    f"\uba54\uc77c\uc740{PERSON}{AT}MAIL{DOT}COM\uc73c\ub85c",
    f"1+{PERSON}{AT}users.noreply.{GITHUB}",
    f"https://site.example/contact/{PERSON}{AT}mail{DOT}com",
    f"https://site.example?to={PERSON}{AT}mail{DOT}com",
    f'"https://","{PERSON}{AT}mail{DOT}com"',
    f"https:\\/\\/site.example\\/{PERSON}{AT}mail{DOT}com",
    f"https:\\/\\/site.example?to={PERSON}{AT}mail{DOT}com",
    f"{PERSON}{AT}2x{DOT}com",
    f"{PERSON}{AT}2x.png{DOT}com",
    f"https://user{AT}site.example/ or {PERSON}{AT}mail{DOT}com",
    f"{PERSON}{AT}example.invalid, {PERSON}{AT}mail{DOT}com",
    f"{PERSON}{AT}example{DOT}company",
    f"{PERSON}{AT}example.invalid.mail{DOT}com",
]
NOT_MAILS = [
    f"user.email=test{AT}example.invalid",
    f"{PERSON}{AT}site.example, {PERSON}{AT}example{DOT}com.",
    f"https://user{AT}api.anthropic{DOT}com",
    f"https://user:word{AT}api.anthropic{DOT}com/v1",
    f"https:\\/\\/user{AT}api.anthropic{DOT}com",
    f"logo{AT}2x.png icon{AT}3x.webp, static/logo{AT}2x.PNG.",
    "@pytest.mark.parametrize",
    "    @functools.cached_property",
    "product = left @ right.T",
    "product = left@right.T",
    "uses: astral-sh/setup-uv@0a1b2c # v10.3.3",
    "name@1.2.3",
    "'\u3000@x'",
]


@pytest.mark.parametrize("line", ACCOUNTS)
def test_an_account_address_is_caught(line: str) -> None:
    reasons = [v.message for v in public_safety.check_text(line)]
    assert "account address, not a listed organisation" in reasons


@pytest.mark.parametrize("line", MAILS)
def test_a_mail_address_is_caught(line: str) -> None:
    assert "mail address" in [v.message for v in public_safety.check_text(line)]


@pytest.mark.parametrize("line", [*NOT_ACCOUNTS, *NOT_MAILS])
def test_what_is_no_account_or_mail_address_passes(line: str) -> None:
    assert public_safety.check_text(line) == []


def test_license_texts_may_name_their_authors_and_nothing_else(tmp_path: Path) -> None:
    author = f"{PERSON}{AT}mail{DOT}com, https://{GITHUB}/{PERSON}\n"
    old_rules = [
        HOME_MAC + "someone",
        ".".join(["10", "1", "2", "3"]),
        "sk" + "-ant-" + "x" * 20,
        chr(0x2014),
    ]
    excluded = ["THIRD_PARTY_LICENSES/lib/LICENSE", "THIRD_PARTY_LICENSES/lib/README.md"]
    read = [
        "THIRD_PARTY_LICENSES/README.md",
        "tests/fixtures/licenses/README.md",
        "tests/fixtures/licenses/x.txt",
        "docs/THIRD_PARTY_LICENSES/LICENSE",
        "THIRD_PARTY_LICENSES_old/LICENSE",
        "vendor/THIRD_PARTY_LICENSES/LICENSE",
    ]
    for rel in excluded + read:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(author + "\n".join(old_rules), encoding="utf-8")
    found: dict[str, list[int]] = {rel: [] for rel in excluded + read}
    for violation in public_safety.check_repo(tmp_path):
        found[violation.path].append(violation.line)
    assert found == {
        rel: [2, 3, 4, 5] if rel in excluded else [1, 1, 2, 3, 4, 5] for rel in excluded + read
    }


@pytest.mark.parametrize("unit", ["a", "a.", "a-", "a" + AT])
def test_a_long_word_takes_no_long_time(unit: str) -> None:
    """The time grows with the length of the line, not with its square."""
    word = unit * (100_000 // len(unit))
    start = time.monotonic()
    assert public_safety.check_text(word) == []
    assert time.monotonic() - start < 5
