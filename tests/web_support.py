"""Helpers for the screen tests (``docs/WEB.md``): a logged-in client, and a response read
back as HTML with the standard library's parser, so the tests look at what a browser would
build (elements, attributes, form fields, cell texts), not at the bytes.
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final

from django.contrib.auth.models import User
from django.test import Client

from mda.jobs import run_pending, upload, worker_lock
from mda.models import Document
from mda.pages import UploadFile
from mda.run_case import GivenResult
from tests.case_builders import FAKE, page
from tests.extraction_builders import extraction

REVIEWER: Final = "reviewer"
VOID: Final = frozenset({"meta", "link", "input", "img", "br"})


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    parent: "Element | None" = None
    text: str = ""
    """All the text inside, children included."""


@dataclass
class Form:
    action: str
    method: str
    fields: dict[str, str] = field(default_factory=dict)


class Page(HTMLParser):
    """A parsed response: every element in document order with its text."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.html = html
        self.elements: list[Element] = []
        self._open: list[Element] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        parent = self._open[-1] if self._open else None
        element = Element(tag, {name: value or "" for name, value in attrs}, parent)
        self.elements.append(element)
        if tag not in VOID:
            self._open.append(element)

    def handle_endtag(self, tag: str) -> None:
        assert self._open, f"</{tag}> closes nothing"
        assert self._open[-1].tag == tag, f"</{tag}> closes <{self._open[-1].tag}>"
        self._open.pop()

    def handle_data(self, data: str) -> None:
        for element in self._open:
            element.text += data

    @staticmethod
    def _inside(element: Element, outer: Element) -> bool:
        above: Element | None = element
        while above is not None:
            if above is outer:
                return True
            above = above.parent
        return False

    def find(self, tag: str | None = None, **attrs: str) -> list[Element]:
        """Elements with these attributes (``data_cell`` for ``data-cell``)."""
        wanted = {name.replace("_", "-"): value for name, value in attrs.items()}
        return [
            e
            for e in self.elements
            if (tag is None or e.tag == tag)
            and all(e.attrs.get(name) == value for name, value in wanted.items())
        ]

    def cell(self, name: str, **inside: str) -> str:
        """The text of the one ``data-cell`` of this name (inside the one element with the
        given attributes), without the space around it."""
        cells = self.find(data_cell=name)
        if inside:
            (outer,) = self.find(**inside)
            cells = [c for c in cells if self._inside(c, outer)]
        assert len(cells) == 1, (name, inside, len(cells))
        return " ".join(cells[0].text.split())

    def has_cell(self, name: str) -> bool:
        return bool(self.find(data_cell=name))

    def forms(self) -> list[Form]:
        """Every form with its fields as a browser would send them unchanged: the first option
        of a select unless one is selected; a text input without its line breaks; a textarea
        without the one line break right after its tag; every line break sent as CRLF."""
        found: list[Form] = []
        for form in self.find("form"):
            sent: dict[str, str] = {}
            for e in self.elements:
                if not self._inside(e, form) or "name" not in e.attrs:
                    continue
                name = e.attrs["name"]
                if e.tag == "input":
                    value = e.attrs.get("value", "")
                    if e.attrs.get("type", "text") == "text":
                        value = value.replace("\r", "").replace("\n", "")
                    sent[name] = _crlf(value)
                elif e.tag == "textarea":
                    sent[name] = _crlf(e.text.replace("\r\n", "\n").removeprefix("\n"))
                elif e.tag == "select":
                    options = [o for o in self.find("option") if self._inside(o, e)]
                    chosen = [o for o in options if "selected" in o.attrs] or options
                    sent[name] = chosen[0].attrs["value"]
            found.append(Form(form.attrs.get("action", ""), form.attrs.get("method", ""), sent))
        return found

    def form(self, action_end: str, **fields: str) -> dict[str, str]:
        """The fields of the one form whose action ends so and which sends ``fields``."""
        matches = [
            form.fields
            for form in self.forms()
            if form.action.endswith(action_end)
            and all(form.fields.get(name) == value for name, value in fields.items())
        ]
        assert len(matches) == 1, (action_end, fields, len(matches))
        return matches[0]

    def options(self, **select_fields: str) -> list[tuple[str, list[str]]]:
        """(group label, option values) of the choice form that sends these fields."""
        (form,) = [
            element
            for element, sent in zip(self.find("form"), self.forms(), strict=True)
            if sent.action.endswith("/choice/")
            and all(sent.fields.get(name) == value for name, value in select_fields.items())
        ]
        return [
            (
                group.attrs["label"],
                [o.attrs["value"] for o in self.find("option") if self._inside(o, group)],
            )
            for group in self.find("optgroup")
            if self._inside(group, form)
        ]


def _crlf(text: str) -> str:
    return "\r\n".join(re.split("\r\n|\r|\n", text))


def page_of(content: bytes) -> Page:
    return Page(content.decode())


def reviewer(*, enforce_csrf_checks: bool = False) -> Client:
    """A client logged in as ``REVIEWER`` (made on first use, with no usable password)."""
    user, _ = User.objects.get_or_create(username=REVIEWER)
    client = Client(enforce_csrf_checks=enforce_csrf_checks)
    client.force_login(user)
    return client


def open_review(client: Client, document_id: int) -> Page:
    response = client.get(f"/documents/{document_id}/")
    assert response.status_code == 200
    return page_of(response.content)


def failed_read(shade: int) -> Document:
    """A document whose read failed (the extractor has no answer for its page)."""
    document = upload([UploadFile("p1.png", page(shade))], actor="tester")
    with worker_lock() as lock:
        run_pending(lock, GivenResult(extraction(), b"{}", "0" * 64), FAKE)
    return Document.objects.get(pk=document.pk)
