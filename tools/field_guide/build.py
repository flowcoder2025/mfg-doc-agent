"""Build the field guide from ``content.yaml`` and the files beside it.

``index_html`` puts the style, the scripts, the content and the pictures (base64) into
``template.html``, so the page is one file that asks for nothing else. ``guide_md`` fills
``guide.md``. Both return the text; ``__main__`` writes it.
"""

import json
import re
from base64 import b64encode
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mda.canonical import decimal_fraction, decimal_text
from mda.case_files import read_yaml

HERE: Final = Path(__file__).resolve().parent
CONTENT: Final = HERE / "content.yaml"
GUIDE_DIR: Final = HERE.parents[1] / "docs" / "guide"
INDEX_HTML: Final = GUIDE_DIR / "index.html"
GUIDE_MD: Final = GUIDE_DIR / "GUIDE.md"

type Kind = Literal["data", "weak", "code", "new"]


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Titled(_Shape):
    title: str
    text: str


class Stage(_Shape):
    """Shown with a picture or with a table, never both."""

    name: str
    who: str
    file: str
    img: Literal["page", "review"] | None = None
    do: str
    head: list[str] | None = None
    rows: list[list[str]] | None = None
    site: str

    @model_validator(mode="after")
    def _one_thing_to_show(self) -> Self:
        if (self.head is None) != (self.rows is None):
            raise ValueError("a table has a head and rows")
        if (self.img is None) == (self.head is None):
            raise ValueError("a stage has a picture or a table")
        if self.head is not None and self.rows is not None:
            if not self.head or not self.rows:
                raise ValueError("the table is empty")
            if any(len(row) != len(self.head) for row in self.rows):
                raise ValueError("a row of the table is not as long as its head")
        return self


class Idea(_Shape):
    title: str
    text: str
    seen: str


class FitItem(_Shape):
    id: str
    title: str
    kind: Kind
    how: str
    files: list[str]
    watch: str
    picked: bool


class FitGroup(_Shape):
    group: str
    items: list[FitItem]


type Two[T] = Annotated[list[T], Field(min_length=2, max_length=2)]


class Model(_Shape):
    """Two of each: Claude, then Gemma. ``spent_usd`` is a ``DecimalText``."""

    names: Two[str]
    wrong: Two[int]
    missed: Two[int]
    cells: int
    made_up: Two[str]
    blank: int
    clean: Two[str]
    passed: Two[str]
    median: Two[str]
    longest: Two[str]
    spent_usd: str
    runs: Annotated[int, Field(gt=0)]
    sec: Two[float]
    about: str
    calc: str

    def usd(self) -> Fraction:
        """What one reading cost on average."""
        return decimal_fraction(self.spent_usd) / self.runs


class Labels(_Shape):
    site: str
    code: str
    seen: str
    fit_head: list[str]


class Content(_Shape):
    intro: list[str]
    uses: list[Titled]
    stages: list[Stage]
    ideas: list[Idea]
    kinds: dict[Kind, str]
    fit: list[FitGroup]
    model: Model
    test: list[Titled]
    commands: str
    pack: str
    before: list[Titled]
    labels: Labels


def load() -> Content:
    return Content.model_validate(read_yaml(CONTENT))


def _read(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


def _fill(text: str, marks: Iterable[tuple[str, str]]) -> str:
    """Replace each mark of ``text``, which must be there exactly once. All in one pass: what
    was put in is not looked at again. No mark may be part of another."""
    values = dict(marks)
    if not values:
        return text
    for mark in values:
        if any(mark in other for other in values if other != mark):
            raise ValueError(f"{mark} is part of another mark")
        if text.count(mark) != 1:
            raise ValueError(f"{mark} is there {text.count(mark)} times")
    return re.sub("|".join(map(re.escape, values)), lambda found: values[found.group()], text)


# --- the page -------------------------------------------------------------------------------


def _script(value: object) -> str:
    """JSON without ``<``, so nothing in it ends or changes the script element it stands in."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def _picture(name: str) -> str:
    data = (HERE / "img" / f"{name}.png").read_bytes()
    return "data:image/png;base64," + b64encode(data).decode("ascii")


def _page_data(content: Content) -> dict[str, object]:
    """``DATA`` as the scripts read it: rows by position."""
    model = content.model
    numbers: dict[str, object] = model.model_dump(exclude={"spent_usd", "runs"})
    return {
        "stages": [stage.model_dump(exclude_none=True) for stage in content.stages],
        "ideas": [[idea.title, idea.text, idea.seen] for idea in content.ideas],
        "kinds": content.kinds,
        "fit": [
            [
                group.group,
                [
                    [i.id, i.title, i.kind, i.how, i.files, i.watch, int(i.picked)]
                    for i in group.items
                ],
            ]
            for group in content.fit
        ],
        "model": numbers | {"usd": decimal_text(model.usd())},
        "test": [[row.title, row.text] for row in content.test],
        "commands": content.commands,
        "pack": content.pack,
        "before": [[row.title, row.text] for row in content.before],
    }


def index_html() -> str:
    data = _script(_page_data(load()))
    pictures = _script({name: _picture(name) for name in ("page", "review")})
    return _fill(
        _read("template.html"),
        (
            ("/*CSS*/", _read("style.css")),
            ("<!--REST-->", _read("rest.html")),
            ("/*RULES*/", _read("rules.js").rstrip("\n")),
            ("/*DATA*/", f"const DATA = {data};\nconst IMG = {pictures};"),
            ("/*APP*/", _fill(_read("app.js"), [("/*MORE*/", _read("more.js"))])),
            ("/*LINKS*/", _read("links.js").rstrip("\n")),
        ),
    )


# --- the document ---------------------------------------------------------------------------


def _table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    def line(cells: Iterable[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    body = [line(cell.lstrip("!").replace("|", "\\|") for cell in row) for row in rows]
    return "\n".join([line(head), "|" + "---|" * len(head), *body])


def _stages(content: Content) -> Iterable[str]:
    for number, stage in enumerate(content.stages, 1):
        yield f"### {number}. {stage.name} ({stage.who})"
        yield stage.do
        if stage.head is not None and stage.rows is not None:
            yield _table(stage.head, stage.rows)
        yield f"{content.labels.site}: {stage.site}"
        yield f"{content.labels.code}: `{stage.file}`"


def _ideas(content: Content) -> Iterable[str]:
    for idea in content.ideas:
        yield f"### {idea.title}"
        yield idea.text
        yield f"{content.labels.seen}: {idea.seen}"


def _fit(content: Content) -> Iterable[str]:
    for group in content.fit:
        yield f"### {group.group}"
        yield _table(
            content.labels.fit_head,
            [
                (
                    i.title,
                    f"**{content.kinds[i.kind]}**",
                    f"{i.how} {', '.join(i.files)}. {i.watch}",
                )
                for i in group.items
            ],
        )


def _model(model: Model) -> Mapping[str, str]:
    cells = {
        "NAMES": model.names,
        "WRONG": [f"{n}개" for n in model.wrong],
        "MISSED": [f"{n}개" for n in model.missed],
        "MADE_UP": model.made_up,
        "PASSED": model.passed,
        "CLEAN": model.clean,
        "TIMES": [f"{a} / {b}" for a, b in zip(model.median, model.longest, strict=True)],
    }
    return {
        "ABOUT": model.about,
        "CELLS": f"{model.cells:,}",
        "BLANK": str(model.blank),
        **{name: " | ".join(texts) for name, texts in cells.items()},
    }


def guide_md() -> str:
    content = load()
    texts = {
        "INTRO": "\n\n".join(content.intro),
        "USES": "\n".join(f"- **{row.title}**: {row.text}" for row in content.uses),
        "STAGES": "\n\n".join(_stages(content)),
        "IDEAS": "\n\n".join(_ideas(content)),
        "FIT": "\n\n".join(_fit(content)),
        **_model(content.model),
        "TEST": "\n".join(f"{n}. **{r.title}.** {r.text}" for n, r in enumerate(content.test, 1)),
        "PACK": content.pack,
        "COMMANDS": content.commands,
        "BEFORE": "\n".join(f"- [ ] **{row.title}.** {row.text}" for row in content.before),
    }
    return _fill(_read("guide.md"), ((f"<!--{name}-->", text) for name, text in texts.items()))
