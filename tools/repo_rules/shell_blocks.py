"""No comment in the shell blocks of the documents: an interactive zsh does not take
``#`` for a comment, so a pasted block with one runs something else than it says.

Every ``.md`` file of the repository is read. A block is a fence of three or more
backticks or tildes whose language is in ``SHELL_LANGUAGES``, at any indentation, also in
a list item. A line in it is a violation when a word on it starts with ``#``, after a
blank or an operator, in a quoted string and in a here-document too.

Markdown's rules of nesting are not followed. Fences that could be read in more than one
way are refused instead, in blocks of every language: one in a quotation, one inside a
block that could close it but does not stand in the column of the opening one or has
something before or after it, a line of a block that stands left of the opening fence
(it ends a list item, and the block with it), and a block that is not closed.
"""

import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from tools.repo_rules.common import Violation, read_text, repo_files

SHELL_LANGUAGES = frozenset(
    {"sh", "bash", "zsh", "shell", "console", "shell-session", "shellsession"}
)

_MARKER = r"\s|[-*+]\s|\d+[.)]\s"  # indentation or a list marker
_FENCE = re.compile(
    rf"(?P<before>(?:{_MARKER})*(?P<quoted>>(?:>|{_MARKER})*)?)(?P<fence>`{{3,}}|~{{3,}})"
    r"(?P<after>\s*\{?\.?(?P<language>[\w+-]*)(?P<rest>.*))"
)
# A word also starts after an operator of the shell.
COMMENT = re.compile(r"(?:^|[\s;&|()>])#")

QUOTED = "a fence in a quotation is not read: move the block out of the quotation"
UNCLEAR = (
    "a fence inside a block that may or may not close it: put a closing fence in the column"
    " of the opening one, with nothing after it; around an example, make the outer fence"
    " longer or of the other kind"
)
LEFT = (
    "a line left of its block's opening fence, which may end the block: indent the block's"
    " lines to the column of that fence"
)
NOT_CLOSED = "a block that is not closed: close it in the column of its opening fence"


def _read(text: str) -> Iterator[tuple[int, str, str]]:
    """The lines inside shell blocks and what is refused, with their numbers from 1; the
    last item says why it is refused and is empty for a line of a shell block."""
    fence = ""  # the open block's, or empty outside a block
    column = opened = 0  # where it stands, and its line
    shell = left = False  # left: a line left of the open block's fence was refused
    for lineno, line in enumerate(text.splitlines(), start=1):
        spaced = line.expandtabs(4)
        found = _FENCE.fullmatch(spaced)
        if fence:
            if found is None or not found["fence"].startswith(fence):
                # Blanks are spaces and tabs: a no-break space is text, here and below.
                text_at = len(spaced) - len(spaced.lstrip(" "))
                if not left and spaced.strip(" ") and text_at < column:
                    left = True
                    yield lineno, line, LEFT
                if shell:
                    yield lineno, line, ""
            elif (
                not found["before"].strip(" ")
                and len(found["before"]) == column
                and not found["after"].strip(" ")
            ):
                fence = ""
            else:
                yield lineno, line, UNCLEAR
            continue
        # After backticks a further backtick makes it code within a line, not a fence.
        if found is None or (found["fence"][0] == "`" and "`" in found["rest"]):
            continue
        if found["quoted"]:
            yield lineno, line, QUOTED
            continue
        fence, column, opened = found["fence"], len(found["before"]), lineno
        shell, left = found["language"].lower() in SHELL_LANGUAGES, False
    if fence:
        yield opened, "", NOT_CLOSED


def shell_lines(text: str) -> Iterator[tuple[int, str]]:
    """The lines inside shell blocks, with their numbers from 1."""
    return ((lineno, line) for lineno, line, refused in _read(text) if not refused)


def check_text(text: str, rel: str = "<string>") -> list[Violation]:
    return sorted(
        Violation(rel, lineno, refused or "a comment in a shell block")
        for lineno, line, refused in _read(text)
        if refused or COMMENT.search(line)
    )


def check_files(root: Path, rel_paths: Iterable[str]) -> list[Violation]:
    found: list[Violation] = []
    for rel in rel_paths:
        if rel.lower().endswith(".md"):
            found.extend(check_text(read_text(root / rel) or "", rel))
    return found


def check_repo(root: Path) -> list[Violation]:
    return check_files(root, repo_files(root))
