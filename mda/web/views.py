"""The request handlers of the screens (plan 5.12; ``docs/WEB.md``).

A handler reads through ``mda.screens`` (one read transaction per screen) and writes only by
calling ``mda.review_writes``, ``mda.ledger`` and ``mda.jobs``; it writes to no model itself.
Everything that changes state is a POST with Django's CSRF token. The actor is always the
logged-in user, never a form field.

After a write the browser is sent back to the review screen. A refused one writes nothing and
answers with the review screen as it is now and what happened: 409 for a ``Conflict``, 400 for
a request that cannot be carried out. The write functions run outside any transaction of the
handler: ``approve`` and ``hold`` take their own write lock.
"""

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import partial, wraps
from pathlib import Path
from typing import Concatenate, Final, assert_never

from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import LogoutView
from django.core.exceptions import BadRequest
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe
from mdcontract._types import is_blank_reason
from mdcontract.enums import ChoiceKind, DocType

from mda import jobs, ledger
from mda.exports import MAX_DOCUMENT_ID, ExportRefused, inbound_csv, outbound_csv
from mda.labels import named
from mda.ledger import (
    AlreadyApproved,
    Approved,
    Conflict,
    ConflictWhy,
    Held,
    NotApprovable,
    NotApprovableWhy,
)
from mda.master import MasterDataError
from mda.pages import MAX_UPLOAD_BYTES, RejectReason, UploadFile, UploadRejected
from mda.review_inputs import DecisionMissing
from mda.review_writes import (
    WriteConflict,
    WriteRefused,
    line_feeds,
    qty_from_text,
    write_choice,
    write_confirmed_qty,
    write_field_edit,
)
from mda.screens import (
    ReviewScreen,
    document_exists,
    has_master,
    inbox_screen,
    page_file,
    review_screen,
)

ASSETS: Final = Path(__file__).resolve().parent / "assets"
_VERSION: Final = re.compile("[0-9]{1,18}")
_PAGE: Final = re.compile("[0-9]{1,9}")
_DOCUMENT: Final = re.compile("[0-9]{1,19}")
_CHOICE_VALUE_MAX: Final = 255  # mda.models.Choice.value; SQLite does not enforce it
_QTY_MAX: Final = 32  # mda.models.ConfirmedQty.qty, likewise
_NOTHING_WRITTEN: Final = "아무것도 저장하지 않았습니다."


@dataclass(frozen=True, slots=True)
class Notice:
    """What the person is told above the screen. ``detail``: the function's own message."""

    text: str
    detail: str | None = None


class FormError(ValueError):
    """A form field that is missing or cannot be read. The message is for the person."""


# --- form fields -----------------------------------------------------------------------------


def _optional(request: HttpRequest, name: str) -> str | None:
    """A text field, or None when the form has none. NUL and lone surrogates are refused:
    UTF-8 cannot hold a surrogate, and SQLite's own functions end a text at a NUL. A browser
    sends every line break as CRLF; it is read back as the one line feed it was on the screen."""
    value: object = request.POST.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or any(c == "\0" or "\ud800" <= c <= "\udfff" for c in value):
        raise FormError("쓸 수 없는 글자가 들어 있습니다.")
    return line_feeds(value)


def _text(request: HttpRequest, name: str) -> str:
    value = _optional(request, name)
    if value is None:
        raise FormError(f"폼에 {name} 칸이 없습니다.")
    return value


def _version(request: HttpRequest, name: str) -> int:
    """A version number the screen put in a hidden field: ASCII digits, at most 18."""
    value = _text(request, name)
    if _VERSION.fullmatch(value) is None:
        raise FormError(f"{name} 칸이 숫자가 아닙니다. 화면을 새로 열어 주세요.")
    return int(value)


def _actor(request: HttpRequest) -> str:
    return request.user.get_username()


# --- answers ---------------------------------------------------------------------------------


def _review(
    request: HttpRequest,
    document_id: int,
    *,
    status: int = 200,
    notice: Notice | Callable[[ReviewScreen], Notice] | None = None,
    approve_reason: str = "",
    hold_reason: str = "",
) -> HttpResponse:
    """The review screen as the document is now. ``notice`` may depend on that screen. The
    reason a person was writing stays in its form."""
    screen = review_screen(document_id)
    context = {
        "screen": screen,
        "notice": notice(screen) if callable(notice) else notice,
        "approve_reason": approve_reason,
        "hold_reason": hold_reason,
    }
    return render(request, "review.html", context, status=status)


def _back(document_id: int) -> HttpResponse:
    return HttpResponseRedirect(reverse("review", args=[document_id]))


def _require_document(document_id: int) -> None:
    if not document_exists(document_id):
        raise Http404("no such document")


def _inbox(
    request: HttpRequest, *, status: int = 200, notice: Notice | None = None
) -> HttpResponse:
    asked = request.GET.get("page", "")
    page = int(asked) if _PAGE.fullmatch(asked) is not None else 1
    context = {"screen": inbox_screen(page), "notice": notice}
    return render(request, "inbox.html", context, status=status)


def _with_master[**P](
    view: Callable[Concatenate[HttpRequest, P], HttpResponse],
) -> Callable[Concatenate[HttpRequest, P], HttpResponse]:
    """503 where a reconciliation needs master data that is missing or was changed after it
    was loaded (``MasterDataError``; nothing is written then)."""

    @wraps(view)
    def wrapped(request: HttpRequest, /, *args: P.args, **kwargs: P.kwargs) -> HttpResponse:
        try:
            return view(request, *args, **kwargs)
        except MasterDataError as error:
            return render(request, "unavailable.html", {"detail": str(error)}, status=503)

    return wrapped


# --- screens ---------------------------------------------------------------------------------


@require_safe
@_with_master
def inbox(request: HttpRequest) -> HttpResponse:
    return _inbox(request)


@require_safe
@_with_master
def review(request: HttpRequest, document_id: int) -> HttpResponse:
    _require_document(document_id)
    return _review(request, document_id)


@require_safe
def page_image(request: HttpRequest, document_id: int, number: int) -> HttpResponse:
    _require_document(document_id)
    found = page_file(document_id, number)
    if found is None:
        raise Http404("no such page")
    response = HttpResponse(found.data, content_type=found.content_type)
    response.headers["Cache-Control"] = "private, no-store"
    return response


# --- the exports ------------------------------------------------------------------------------


def _export(
    request: HttpRequest, made: Callable[[Collection[int] | None], bytes], name: str
) -> HttpResponse:
    """The approved documents of one route as CSV (``mda.exports``), all or those named with
    ``document``. An id that is not in the file is not explained: the answer would tell the
    document's status. The file is complete before anything is sent."""
    given = request.GET.getlist("document")
    asked = [int(value) for value in given if _DOCUMENT.fullmatch(value) is not None]
    if len(asked) != len(given) or any(value > MAX_DOCUMENT_ID for value in asked):
        raise BadRequest("a document id is a number")
    try:
        data = made(asked if given else None)
    except (ExportRefused, DecisionMissing) as error:
        return render(request, "export_refused.html", {"detail": str(error)}, status=500)
    response = HttpResponse(data, content_type="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


@require_safe
@_with_master
def export_inbound(request: HttpRequest) -> HttpResponse:
    return _export(request, inbound_csv, "inbound.csv")


@require_safe
@_with_master
def export_outbound(request: HttpRequest) -> HttpResponse:
    return _export(request, outbound_csv, "outbound.csv")


# --- uploads ---------------------------------------------------------------------------------


@require_POST
@_with_master
def upload(request: HttpRequest) -> HttpResponse:
    if not has_master():
        # Master data is loaded into a database without documents only: one uploaded now
        # would lock it out for good.
        text = "기준 데이터가 없어 올리지 않았습니다. 문서가 생기지 않았습니다."
        return _inbox(request, status=503, notice=Notice(text))
    # A part with an empty file name is a text: empty when no file was chosen.
    if any(request.POST.getlist("files")):
        text = "올리지 못했습니다: 파일이 아닌 글이 섞여 있습니다. 문서가 생기지 않았습니다."
        return _inbox(request, status=400, notice=Notice(text))
    files = request.FILES.getlist("files")
    try:
        # The sizes first: nothing is read into memory for an upload that is too large.
        if sum(file.size or 0 for file in files) > MAX_UPLOAD_BYTES:
            raise UploadRejected(RejectReason.TOO_LARGE, "the files together")
        jobs.upload(
            [UploadFile(file.name or "", file.read()) for file in files], actor=_actor(request)
        )
    except UploadRejected as error:
        text = f"올리지 못했습니다: {named(error.reason).label}. 문서가 생기지 않았습니다."
        return _inbox(request, status=400, notice=Notice(text, error.message))
    return HttpResponseRedirect(reverse("inbox"))


# --- what a person writes while reviewing ----------------------------------------------------


def _write(
    request: HttpRequest, document_id: int, write: Callable[[int, int], int]
) -> HttpResponse:
    """Carry out one of ``mda.review_writes``' functions for the extraction version and the
    ``row_version`` the screen showed. When the document has changed since, the answer is that
    of an approval's ``Conflict``: what was typed was meant for the old screen (a quantity for
    the unit named there), so it is not put back into the form."""
    _require_document(document_id)
    try:
        seen = _version(request, "extraction_version")
        write(seen, _version(request, "row_version"))
    except FormError as error:
        return _review(
            request, document_id, status=400, notice=Notice(f"{error} {_NOTHING_WRITTEN}")
        )
    except WriteConflict:
        notice = partial(_conflict_notice, ConflictWhy.ROW_VERSION)
        return _review(request, document_id, status=409, notice=notice)
    except WriteRefused as error:
        detail = str(error)

        def why(screen: ReviewScreen) -> Notice:
            if not screen.editable:
                text = f"{screen.status.label} 상태의 문서에는 쓸 수 없습니다."
            elif screen.extraction_version != seen:
                text = "그 사이에 문서를 다시 읽어 값이 새로 뽑혔습니다. 새 값을 봐 주세요."
            else:
                text = "이 문서에 쓸 수 없는 값입니다."
            return Notice(f"{text} {_NOTHING_WRITTEN}", detail)

        return _review(request, document_id, status=400, notice=why)
    return _back(document_id)


@require_POST
@_with_master
def edit(request: HttpRequest, document_id: int) -> HttpResponse:
    return _write(
        request,
        document_id,
        lambda seen, row_version: write_field_edit(
            document_id,
            _text(request, "path"),
            _text(request, "value"),
            extraction_version=seen,
            row_version=row_version,
            actor=_actor(request),
            from_browser=True,
        ),
    )


def _choice_kind(request: HttpRequest) -> ChoiceKind:
    """The four kinds the screen offers. A document kind is chosen with a re-read."""
    given = _text(request, "kind")
    if given not in {kind.value for kind in ChoiceKind} or given == ChoiceKind.DOC_TYPE.value:
        raise FormError("고를 수 있는 종류가 아닙니다.")
    return ChoiceKind(given)


def _choice_value(request: HttpRequest) -> str:
    value = _text(request, "value")
    if not value or len(value) > _CHOICE_VALUE_MAX:
        raise FormError("목록에서 하나를 골라 주세요.")
    return value


@require_POST
@_with_master
def choice(request: HttpRequest, document_id: int) -> HttpResponse:
    return _write(
        request,
        document_id,
        lambda seen, row_version: write_choice(
            document_id,
            _choice_kind(request),
            _text(request, "target"),
            _choice_value(request),
            extraction_version=seen,
            row_version=row_version,
            actor=_actor(request),
        ),
    )


def _qty(request: HttpRequest) -> int:
    text = _text(request, "qty")
    try:
        if len(text) > _QTY_MAX:
            raise WriteRefused("too many digits")
        return qty_from_text(text)
    except WriteRefused as error:
        raise FormError(f"확정 수량은 0 이상의 정수입니다(숫자만, {_QTY_MAX}자리까지).") from error


@require_POST
@_with_master
def confirmed_qty(request: HttpRequest, document_id: int) -> HttpResponse:
    return _write(
        request,
        document_id,
        lambda seen, row_version: write_confirmed_qty(
            document_id,
            _text(request, "line_id"),
            _qty(request),
            extraction_version=seen,
            row_version=row_version,
            actor=_actor(request),
        ),
    )


# --- approve, hold, read again ---------------------------------------------------------------


def _conflict_notice(why: ConflictWhy, screen: ReviewScreen) -> Notice:
    match why:
        case ConflictWhy.ROW_VERSION:
            text = "화면을 연 뒤에 이 문서가 바뀌었습니다."
        case ConflictWhy.DIGEST:
            what = (
                "앞선 문서, 그 사이 승인된 같은 파일이나 같은 고객의 문서 등"
                if screen.outbound
                else "같은 발주의 남은 수량, 앞선 문서, 그 사이 승인된 같은 파일이나 "
                "같은 거래처의 문서"
            )
            text = f"화면을 연 뒤에 대조에 쓰이는 값이 바뀌었습니다({what})."
        case ConflictWhy.STATUS:
            text = "이 문서는 지금 상태에서 보류할 수 없습니다."
        case _:
            assert_never(why)
    return Notice(
        f"{text} {_NOTHING_WRITTEN} 아래는 지금 다시 읽은 결과입니다. 다시 확인해 주세요."
    )


def _already_approved_notice(screen: ReviewScreen) -> Notice:
    nothing = "새로 쌓인 것은 없습니다" if screen.inbound else "아무것도 바뀌지 않았습니다"
    return Notice(f"이미 승인된 문서입니다. {nothing}.")


def _not_approvable_notice(why: NotApprovableWhy) -> Notice:
    match why:
        case NotApprovableWhy.STATUS:
            text = "검토 대기 상태의 문서만 승인할 수 있습니다."
        case NotApprovableWhy.BLOCKED:
            text = "풀리지 않은 것이 있어 승인할 수 없습니다. 풀거나 보류해 주세요."
        case NotApprovableWhy.NO_REASON:
            text = "어긋난 곳이 있는 문서는 사유를 적어야 승인됩니다."
        case _:
            assert_never(why)
    return Notice(f"{text} {_NOTHING_WRITTEN}")


@require_POST
@_with_master
def approve(request: HttpRequest, document_id: int) -> HttpResponse:
    _require_document(document_id)
    reason: str | None = None
    try:
        reason = _optional(request, "reason")
        row_version = _version(request, "row_version")
        digest = _text(request, "digest")
    except FormError as error:
        notice = Notice(f"{error} {_NOTHING_WRITTEN}")
        return _review(request, document_id, status=400, notice=notice, approve_reason=reason or "")
    result = ledger.approve(document_id, row_version, digest, reason, _actor(request))
    match result:
        case Approved():
            return _back(document_id)
        case AlreadyApproved():
            return _review(request, document_id, notice=_already_approved_notice)
        case Conflict():
            return _review(
                request,
                document_id,
                status=409,
                notice=partial(_conflict_notice, result.why),
                approve_reason=reason or "",
            )
        case NotApprovable():
            notice = _not_approvable_notice(result.why)
            return _review(
                request, document_id, status=400, notice=notice, approve_reason=reason or ""
            )
        case _:
            assert_never(result)


@require_POST
@_with_master
def hold(request: HttpRequest, document_id: int) -> HttpResponse:
    _require_document(document_id)
    reason = ""
    try:
        reason = _text(request, "reason")
        row_version = _version(request, "row_version")
        if is_blank_reason(reason):
            raise FormError("보류에는 사유가 필요합니다.")
    except FormError as error:
        notice = Notice(f"{error} {_NOTHING_WRITTEN}")
        return _review(request, document_id, status=400, notice=notice, hold_reason=reason)
    result = ledger.hold(document_id, row_version, reason, _actor(request))
    match result:
        case Held():
            return _back(document_id)
        case Conflict():
            return _review(
                request,
                document_id,
                status=409,
                notice=partial(_conflict_notice, result.why),
                hold_reason=reason,
            )
        case _:
            assert_never(result)


@require_POST
@_with_master
def reread(request: HttpRequest, document_id: int) -> HttpResponse:
    _require_document(document_id)
    try:
        given = _optional(request, "doc_type") or None
        if given is not None and given not in {kind.value for kind in jobs.CHOOSABLE_DOC_TYPES}:
            raise FormError("고를 수 있는 문서 종류가 아닙니다.")
        doc_type = None if given is None else DocType(given)
        jobs.reread(document_id, actor=_actor(request), doc_type=doc_type)
    except FormError as error:
        return _review(
            request, document_id, status=400, notice=Notice(f"{error} {_NOTHING_WRITTEN}")
        )
    except jobs.RereadRefused as error:
        detail = str(error)

        def why(screen: ReviewScreen) -> Notice:
            text = (
                "문서 종류를 골라야 다시 읽습니다."
                if screen.doc_type_required
                else f"{screen.status.label} 상태의 문서는 다시 읽을 수 없습니다."
            )
            return Notice(f"{text} {_NOTHING_WRITTEN}", detail)

        return _review(request, document_id, status=400, notice=why)
    return _back(document_id)


# --- logout, and the error pages -------------------------------------------------------------


class Logout(LogoutView):
    """Django's logout, always followed by the login page: a ``next`` is not read (Django
    shows a page of its own when it names the logout itself)."""

    def get_redirect_url(self) -> str:
        return ""


# Django's own 400, 403, 404 and 500 handlers ask for a CSRF token and so read the form: when
# the form cannot be read, the error page fails too, without the response headers. These do not
# touch it. For a URL that is not there it was never read before. (``403_csrf.html`` is shown by
# the CSRF check itself.)


def bad_request(request: HttpRequest, exception: Exception) -> HttpResponse:
    del exception
    return render(request, "400.html", status=400)


def permission_denied(request: HttpRequest, exception: Exception) -> HttpResponse:
    del exception
    return render(request, "403.html", status=403)


def not_found(request: HttpRequest, exception: Exception) -> HttpResponse:
    del exception
    return render(request, "404.html", status=404)


def server_error(request: HttpRequest) -> HttpResponse:
    del request  # nothing of a request that failed is looked at again
    return HttpResponse(render_to_string("500.html"), status=500)


# --- the two fixed files ---------------------------------------------------------------------


def _asset(name: str, content_type: str) -> HttpResponse:
    response = HttpResponse((ASSETS / name).read_bytes(), content_type=content_type)
    response.headers["Cache-Control"] = "no-cache"
    return response


@login_not_required
@require_safe
def stylesheet(request: HttpRequest) -> HttpResponse:
    del request
    return _asset("app.css", "text/css; charset=utf-8")


@login_not_required
@require_safe
def script(request: HttpRequest) -> HttpResponse:
    del request
    return _asset("app.js", "text/javascript; charset=utf-8")
