"""No comment in the documents' shell blocks (docs/CHECKS.md)."""

from pathlib import Path

import pytest

from tools.repo_rules import shell_blocks
from tools.repo_rules.common import REPO_ROOT

LANGUAGES = ("bash", "zsh", "shell", "console", "shell-session", "shellsession")


def test_the_shell_blocks_can_be_pasted() -> None:
    assert shell_blocks.check_repo(REPO_ROOT) == []


def test_the_repository_has_shell_blocks_to_read() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert len(list(shell_blocks.shell_lines(readme))) > 10


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("```sh\nmake all  # everything\n```\n", [2]),
        ("```sh\n# first\nmake\n  # then\n```\n", [2, 4]),
        ("```sh\nmake #\n#!x\n```\n", [2, 3]),
        ("```sh\nmake;# a\nmake &&# b\n```\n", [2, 3]),
        *[(f"```{name}\nmake # x\n```\n", [2]) for name in LANGUAGES],
        ("```SH\nmake # x\n```\n", [2]),
        ("``` sh title=x\nmake # x\n```\n", [2]),
        ("```{.sh}\nmake # x\n```\n", [2]),
        ("~~~sh\nmake # x\n~~~\n", [2]),
        # Indented, in a list item.
        ("1. Step\n\n   ```sh\n   make # x\n   ```\n", [4]),
        ("- ```sh\n  make # x\n  ```\n", [2]),
        ("1.    ```sh\n      make\n      ```\n\n```sh\nmake # x\n```\n", [6]),
        ("-\t```sh\n\tmake # x\n\t```\n", [2]),
        ("1) ```sh\n   a\n   ```\n2) ```sh\n   b # y\n   ```\n", [5]),
        ("+ ```sh\n  a\n  ```\n+ ```sh\n  b # y\n  ```\n", [5]),
        # Not closed by a shorter fence or by the other kind.
        ("````sh\n```\nmake # x\n````\n", [3]),
        ("```sh\n~~~\nmake # x\n```\n", [3]),
        # The second block of a file, after one that is no shell block.
        ("```text\n# x\n```\n\n```sh\nmake # x\n```\n", [6]),
        ("```sh\r\nmake # x\r\n```\r\n", [2]),
        ("```sh\nrun - <<'PY'\nx = 1  # one\nPY\n```\n", [3]),
    ],
)
def test_a_planted_comment_is_caught(text: str, lines: list[int]) -> None:
    assert [v.line for v in shell_blocks.check_text(text)] == lines


@pytest.mark.parametrize(
    "text",
    [
        "```sh\nmake all\n```\n\n# Heading\n",
        "```sh\necho $# ${#name} a#b page.html#top \\#x '#x'\n```\n",
        "```python\nx = 1  # one\n```\n",
        "```\n# output\n```\n",
        "```shellcheck\n# x\n```\n",
        "````text\n```sh\nmake # x\n```\n````\n",  # a printed block
        "Use ```sh``` here.\n# Heading\n",
        "> ```sh``` in a quotation\n",
        "1.    ```sh\n      make\n      ```\n# Heading\n",
        "-\t```sh\n\tmake\n\t```\n# Heading\n",
        "- a\n\n\t```sh\n    make\n    ```\n# Heading\n",  # a tab, then blanks
        "~~~markdown\n```sh\nmake # x\n```\n~~~\n",
        "```sh\nmake\n`````\n# Heading\n",  # closed by a longer fence
    ],
)
def test_what_is_no_comment_passes(text: str) -> None:
    assert shell_blocks.check_text(text) == []


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("> ```sh\n> make\n> ```\n", [1, 3]),
        ("- > ~~~text\n", [1]),
        (">> 1. ```\n", [1]),
    ],
)
def test_a_fence_in_a_quotation_is_refused(text: str, lines: list[int]) -> None:
    found = shell_blocks.check_text(text)
    assert [v.line for v in found] == lines
    assert all("out of the quotation" in v.message for v in found)


UNCLEAR, NOT_CLOSED = shell_blocks.UNCLEAR, shell_blocks.NOT_CLOSED
LEFT = shell_blocks.LEFT
COMMENT = "a comment in a shell block"
AFTER = "\n```sh\nmake # x\n```\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("```sh\nmake\nmake # x\n", [(1, NOT_CLOSED), (3, COMMENT)]),
        ("```text\nx\n", [(1, NOT_CLOSED)]),
        ("# Heading\n\n```text\nx\n", [(3, NOT_CLOSED)]),
        # Something before or after it, or another column.
        ("```sh\n```text\nmake # x\n```\n", [(2, UNCLEAR), (3, COMMENT)]),
        ("```text\n```.\n```\n", [(2, UNCLEAR)]),
        ("```text\n- ```\n```\n", [(2, UNCLEAR)]),
        ("- ```text\n- ```\n  ```\n", [(2, UNCLEAR)]),
        ("  ```text\n> ```\n  ```\n", [(2, UNCLEAR)]),
        ("```text\n ```\n```\n", [(2, UNCLEAR)]),
        ("  ```text\n```\n  ```\n", [(2, UNCLEAR)]),
        # Examples of a fence in a block, each before a shell block with a comment.
        ("```text\n> ```\n```\n" + AFTER, [(2, UNCLEAR), (6, COMMENT)]),
        (
            "```markdown\n    ```sh\n    make\n    ```\n```\n" + AFTER,
            [(2, UNCLEAR), (4, UNCLEAR), (8, COMMENT)],
        ),
        (
            '```python\ndef f():\n    """Run:\n\n    ```sh\n    make\n    ```\n    """\n```\n'
            + AFTER,
            [(5, UNCLEAR), (7, UNCLEAR), (12, COMMENT)],
        ),
        (
            " ```markdown\n   ```sh\n   make\n   ```\n ```\n" + AFTER,
            [(2, UNCLEAR), (4, UNCLEAR), (8, COMMENT)],
        ),
        # Code made by indentation, and a list that ends before its fence is closed.
        (
            "    ~~~text\n\n~~~sh\nmake # x\n~~~\n",
            [(1, NOT_CLOSED), (3, UNCLEAR), (4, LEFT), (5, UNCLEAR)],
        ),
        (
            "- ```text\n  x\n" + AFTER,
            [(1, NOT_CLOSED), (4, UNCLEAR), (5, LEFT), (6, UNCLEAR)],
        ),
    ],
)
def test_an_unclear_fence_is_refused(text: str, expected: list[tuple[int, str]]) -> None:
    assert [(v.line, v.message) for v in shell_blocks.check_text(text)] == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("- ~~~markdown\n```sh\nmake # x\n```\n  ~~~\n", [(2, LEFT)]),
        ("- ```\n~~~sh\n- # H\n  ```\n", [(2, LEFT)]),
        # The line is read as well, and the next block has a first line of its own.
        ("- ```sh\n make # x\n  ```\n", [(2, COMMENT), (2, LEFT)]),
        ("- ```\na\nb\n  ```\n- ```\nc\n  ```\n", [(2, LEFT), (6, LEFT)]),
        ("-\t```\n   a\n\t```\n", [(2, LEFT)]),
        # A blank line, a tab as wide as the fence is deep, and a deeper line.
        ("-   ```\n\n \n\ta\n      b\n    ```\n", []),
    ],
)
def test_a_line_left_of_its_fence_is_refused(text: str, expected: list[tuple[int, str]]) -> None:
    assert [(v.line, v.message) for v in shell_blocks.check_text(text)] == expected


@pytest.mark.parametrize("line", ["```\u00a0", "\u00a0```", "```\u3000"])
def test_only_spaces_and_tabs_are_blanks(line: str) -> None:
    found = shell_blocks.check_text(f"```sh\nmake\n{line}\n# Next steps\n")
    assert [(v.line, v.message) for v in found] == [(1, NOT_CLOSED), (3, UNCLEAR), (4, COMMENT)]
    assert shell_blocks.check_text("```sh\nmake\n``` \t\n# Next steps\n") == []


def test_a_refused_fence_is_no_shell_line() -> None:
    assert list(shell_blocks.shell_lines("```text\nx\n")) == []


def test_planted_tree(tmp_path: Path) -> None:
    block = "```sh\nmake # x\n```\n"
    (tmp_path / "docs").mkdir()
    for name in ("docs/a.md", "B.MD", "c.txt"):
        (tmp_path / name).write_text(block, encoding="utf-8")
    found = shell_blocks.check_repo(tmp_path)
    assert [(v.path, v.line) for v in found] == [("B.MD", 2), ("docs/a.md", 2)]
