"""What a person writes while reviewing a document: a corrected value (``FieldEdit``), a
choice (``Choice``) and a confirmed quantity (``ConfirmedQty``). Plan 4 and 5.8; RULES.md 4.

The screen (WI-012) and ``mda run-case`` (plan 5.2: "고르기는 화면이 쓰는 것과 같은 함수를
부른다") call these functions. Each is one transaction (``BEGIN IMMEDIATE``):

1. The document is read inside the transaction. It must be in review or not_target: an
   approved or held document is final, and a queued, reading or read_failed document has
   no current read to bind a value to. (K28: a not_target document may get a ``doc_type``
   choice; its status stays not_target.)
2. The row is bound to the extraction version the caller saw (``extraction_version``: the
   version shown on the screen; ``run-case`` passes the current one). That must still be
   the document's newest version: a document read again since then has a new version, and
   a value meant for the old one is refused rather than attached to the new one (plan 4:
   rows belong to one extraction version; a new version does not take them).
   The screen also passes the ``row_version`` it showed: when the document has another one
   now, the call is a ``WriteConflict``. What a value means depends on the rest of the
   document (a confirmed quantity is in the unit in effect, K19, which a unit choice, an
   item choice or an edit changes), so it is not written next to values the person did not
   see. ``run-case`` has no older screen and does not pass it (K27).
3. The value is checked against that version the way ``reconcile`` will read it, and
   refused before anything is written (``WriteRefused``) where ``reconcile`` could not take
   it: an edit path that is not ``header.<field>`` or ``line:<line_id>.<field>`` or names a
   field or line the extraction lacks; a choice whose target is not ``doc`` for ``po`` and
   ``doc_type`` or not a line of the extraction for the other kinds; a ``po_line`` value
   that is not of the form ``<po number>#<line_no>`` (RULES.md 4; the contract's pattern,
   as ``ChooseStep`` applies it); a confirmed quantity for a line the extraction lacks, or
   one that is not an integer of 0 or more (K22). Rows are append only, so a row
   ``reconcile`` cannot take would make the document unreconcilable for good.
4. A confirmed quantity is refused unless the document's route is inbound now (the
   extraction's kind, or a valid ``doc_type`` choice; K20): 5.6 "수주에는 수량 규칙, 확정
   수량, 배분 기록이 없다". A quantity written while the route was inbound stays when a
   later ``doc_type`` choice makes it outbound; no outbound rule uses it, though it still
   enters ``input_hashes.confirmed`` (WI-015 tests the outbound side).
5. The row is appended, and the document's ``row_version`` goes up by one (5.8).

What is not refused, because it is a rule outcome and not a malformed input: a choice
whose value names no purchase order, item, line or unit (a ``po_line`` value of the right
form for a line that does not exist included), or a ``doc_type`` that is not delivery_note
or purchase_order (5.6: it is listed in ``invalid_choices``); an edited value that is blank
or does not normalize (5.4, K43: "꼴이 맞지 않음").

``qty_from_text`` turns the text of a confirmed quantity (a form field, a case step's
``qty``) into the integer ``write_confirmed_qty`` takes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from django.db import transaction
from mdcontract._types import PO_LINE_PATTERN, refuse_surrogates
from mdcontract.enums import DOC_TARGET_CHOICES, ChoiceKind, DocStatus, Route
from mdcontract.extraction import ExtractionResult

from mda.canonical import digits_to_int, int_text
from mda.jobs import current_inputs, latest_version
from mda.models import Choice, ConfirmedQty, Document, Extraction, FieldEdit
from mda.normalize import EditPathError, normalize
from mda.normalize import FieldEdit as EditValue
from mda.reconcile import route_of
from mda.reconcile_inputs import Choice as ChoiceValue
from mda.reconcile_inputs import ConfirmedQty as ConfirmedQtyValue
from mda.reconcile_inputs import ReconcileInputError

__all__ = [
    "WRITABLE_STATUSES",
    "WriteConflict",
    "WriteRefused",
    "line_feeds",
    "qty_from_text",
    "write_choice",
    "write_confirmed_qty",
    "write_field_edit",
]

WRITABLE_STATUSES: Final = frozenset({DocStatus.REVIEW, DocStatus.NOT_TARGET})
_DIGITS: Final = re.compile("[0-9]+")
_PO_LINE_FORM: Final = re.compile(refuse_surrogates(PO_LINE_PATTERN))
"""``<po number>#<line_no>``: the contract's pattern, compiled the way
``mdcontract.case.ChooseStep`` compiles it, and applied with ``fullmatch`` as it does."""


class WriteRefused(ValueError):
    """The value was not written: nothing changed, ``row_version`` included."""


class WriteConflict(WriteRefused):
    """The document was changed after the caller's screen was drawn (another
    ``row_version``)."""


@dataclass(frozen=True)
class _Current:
    document: Document
    version: int
    result: ExtractionResult

    def line_ids(self) -> set[str]:
        return {line.line_id for line in self.result.lines}


def _storable(text: str, what: str) -> None:
    """Text SQLite stores as UTF-8: a lone surrogate cannot be written."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise WriteRefused(f"{what} is not storable text: {error}") from error


def _current(document_id: int, seen: int, row_version: int | None) -> _Current:
    """The document (read in the caller's transaction) and its newest extraction, which
    must be the version the caller saw, as must ``row_version`` when it is given. The status
    is checked first: a document without a read to bind to (read_failed with no extraction,
    say) is refused for its status, not for a version number. Messages do not quote the
    caller's versions: an integer of any size is refused, and writing it out could itself
    fail (Python's integer string limit)."""
    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        raise WriteRefused(f"no document {document_id}")
    status = DocStatus(document.status)
    if status not in WRITABLE_STATUSES:
        raise WriteRefused(f"a {status.value} document takes no edit, choice or quantity")
    version = latest_version(document)
    if type(seen) is not int:  # bool is not a version either
        raise WriteRefused("extraction_version is the version the caller saw, an integer")
    if seen != version:
        raise WriteRefused(
            f"the document was read again or the version is wrong: extraction version "
            f"{version} is current, the value was for another one"
        )
    if row_version is not None:
        if type(row_version) is not int:
            raise WriteRefused("row_version is the one the screen showed, an integer")
        if row_version != document.row_version:
            raise WriteConflict(
                f"the document was changed: row_version {document.row_version} is current, "
                f"the value was written on another one"
            )
    extraction = Extraction.objects.filter(document=document, version=version).first()
    if extraction is None:
        raise WriteRefused(f"the document has no extraction version {version}")
    result = ExtractionResult.model_validate_json(extraction.result_json)
    return _Current(document=document, version=version, result=result)


def _route(now: _Current) -> Route:
    """The document's route now: the valid ``doc_type`` choice in effect, else the
    extraction's kind (K20), computed as ``reconcile`` does."""
    choices = [
        ChoiceValue(kind=ChoiceKind(row.kind), target=row.target, value=row.value)
        for row in current_inputs(now.document).choices
    ]
    return route_of(normalize(now.result, [], {}), choices)


def _text_in_use(now: _Current, path: str) -> str | None:
    """The text of the field at ``path`` as the document stands: the last edit, else the
    model's value (None when it gave none)."""
    rows = current_inputs(now.document).field_edits
    edits = [EditValue(path=row.path, value=row.value) for row in rows]
    field = normalize(now.result, edits, {}).field(path)
    return field.model_field.value if field.edit is None else field.edit


def _bump(document: Document) -> int:
    document.row_version += 1
    document.save(update_fields=["row_version"])
    return document.row_version


def line_feeds(text: str) -> str:
    """``text`` with every line break (CRLF, CR) as one line feed: what a browser makes of a
    text it was shown, once the CRLF it sends is read back."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def write_field_edit(
    document_id: int,
    path: str,
    value: str,
    *,
    extraction_version: int,
    actor: str,
    row_version: int | None = None,
    from_browser: bool = False,
) -> int:
    """Append a ``FieldEdit`` for ``extraction_version`` (which must be the newest);
    return the new ``row_version``. Raises ``WriteRefused``, or its ``WriteConflict`` when
    the ``row_version`` given is not the document's (see the module docstring).

    ``from_browser`` (the screen's form): a ``value`` that is the text in use now (the last
    edit of the path, else the model's value) except for its line breaks is that text sent
    back unchanged, and the text in use is stored, to the letter. The rules compare such texts
    letter by letter (R5's name and spec, R10's document number)."""
    if type(path) is not str or type(value) is not str:
        raise WriteRefused("an edit is a path and a value, both text")
    _storable(value, "the value")
    with transaction.atomic():
        now = _current(document_id, extraction_version, row_version)
        try:
            normalize(now.result, [EditValue(path=path, value=value)], {})
        except EditPathError as error:
            raise WriteRefused(f"edit path: {error}") from error
        if from_browser:
            in_use = _text_in_use(now, path)
            if in_use is not None and line_feeds(in_use) == line_feeds(value):
                value = in_use
        FieldEdit.objects.create(
            document=now.document,
            extraction_version=now.version,
            path=path,
            value=value,
            actor=actor,
        )
        return _bump(now.document)


def write_choice(
    document_id: int,
    kind: ChoiceKind,
    target: str,
    value: str,
    *,
    extraction_version: int,
    actor: str,
    row_version: int | None = None,
) -> int:
    """Append a ``Choice`` for ``extraction_version`` (which must be the newest); return
    the new ``row_version``. ``target`` is ``doc`` for ``po`` and ``doc_type``, a line id
    of the extraction otherwise. Raises ``WriteRefused`` or ``WriteConflict`` (as
    ``write_field_edit``)."""
    given_kind: object = kind  # callers outside the type checker (a form) are checked too
    if not isinstance(given_kind, ChoiceKind) or type(target) is not str or type(value) is not str:
        raise WriteRefused("a choice is a ChoiceKind, a target and a value")
    _storable(value, "the value")
    try:
        ChoiceValue(kind=kind, target=target, value=value)
    except ReconcileInputError as error:
        raise WriteRefused(str(error)) from error
    if kind is ChoiceKind.PO_LINE and _PO_LINE_FORM.fullmatch(value) is None:
        raise WriteRefused(f"a po_line value is '<po number>#<line_no>', not {value!r}")
    with transaction.atomic():
        now = _current(document_id, extraction_version, row_version)
        # ChoiceValue checked the form (``doc``, or a line id); a line must exist.
        if kind not in DOC_TARGET_CHOICES and target not in now.line_ids():
            raise WriteRefused(f"the extraction has no line {target}")
        Choice.objects.create(
            document=now.document,
            extraction_version=now.version,
            kind=kind.value,
            target=target,
            value=value,
            actor=actor,
        )
        return _bump(now.document)


def write_confirmed_qty(
    document_id: int,
    line_id: str,
    qty: int,
    *,
    extraction_version: int,
    actor: str,
    row_version: int | None = None,
) -> int:
    """Append a ``ConfirmedQty`` (an integer of 0 or more, in the line's unit; K22) for
    ``extraction_version`` (which must be the newest) of an inbound document; return the
    new ``row_version``. Raises ``WriteRefused`` or ``WriteConflict`` (as
    ``write_field_edit``)."""
    if type(line_id) is not str:
        raise WriteRefused("a confirmed quantity names a line id")
    try:
        ConfirmedQtyValue(line_id=line_id, qty=qty)
    except ReconcileInputError as error:
        raise WriteRefused(str(error)) from error
    with transaction.atomic():
        now = _current(document_id, extraction_version, row_version)
        if line_id not in now.line_ids():
            raise WriteRefused(f"the extraction has no line {line_id}")
        route = _route(now)
        if route is not Route.INBOUND:
            raise WriteRefused(
                f"a {route.value} document has no confirmed quantity (only inbound has one)"
            )
        ConfirmedQty.objects.create(
            document=now.document,
            extraction_version=now.version,
            line_id=line_id,
            qty=int_text(qty),
            actor=actor,
        )
        return _bump(now.document)


def qty_from_text(text: str) -> int:
    """A confirmed quantity written as text: ASCII digits only (K22: "0 이상의 정수").
    A sign, a decimal point, a separator, a space or another script's digits is refused
    (``WriteRefused``). Any number of digits is read (no ``int()`` limit)."""
    if type(text) is not str or _DIGITS.fullmatch(text) is None:
        raise WriteRefused(f"a confirmed quantity is an integer of 0 or more, not {text!r}")
    return digits_to_int(text)
