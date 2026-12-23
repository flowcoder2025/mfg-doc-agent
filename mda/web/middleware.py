"""Two small middlewares (``docs/WEB.md``). Django 5.2 has no content security policy of its
own. ``X-Frame-Options`` and ``X-Content-Type-Options`` come from Django's middlewares, which
``mda/settings.py`` lists right after ``content_security_policy``, so that all three headers
are on every response, also on one an inner middleware or the error handlers made."""

import re
from collections.abc import Callable
from typing import Final

from django.conf import settings
from django.core.exceptions import BadRequest
from django.http import HttpRequest, HttpResponse, UnreadablePostError

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

_LENGTH: Final = re.compile("[0-9]{1,18}")

type GetResponse = Callable[[HttpRequest], HttpResponse]


def content_security_policy(get_response: GetResponse) -> GetResponse:
    def middleware(request: HttpRequest) -> HttpResponse:
        response = get_response(request)
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        return response

    return middleware


class ReadableForms:
    """400 for a form that cannot be read, decided once and before anything else reads it.

    Django reads a form lazily, first in its CSRF check, and lets some malformed headers end
    in a ``LookupError`` or a ``ValueError`` (a 500): a charset that is no text encoding, a
    ``Content-Length`` that is no number. A charset like ``unicode_escape`` it would even
    decode, into lone surrogates. No browser sends any of these. Listed before the CSRF
    middleware, so its ``process_view`` runs first; without the CSRF cookie the body is left
    unread, because that check then refuses the request unread.
    """

    def __init__(self, get_response: GetResponse) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self, request: HttpRequest, view: object, args: object, kwargs: object
    ) -> None:
        del view, args, kwargs
        if request.method != "POST":
            return
        charset = (request.content_params or {}).get("charset", "utf-8")
        if charset.lower() not in {"utf-8", "utf8"}:
            raise BadRequest("forms are UTF-8")
        if _LENGTH.fullmatch(str(request.META.get("CONTENT_LENGTH") or "0")) is None:
            raise BadRequest("the content length is not a number")
        if settings.CSRF_COOKIE_NAME not in request.COOKIES:
            return
        try:
            len(request.POST)
        except UnreadablePostError:
            return  # the connection broke; the CSRF check then finds no token
        except (LookupError, ValueError) as error:
            raise BadRequest("the form does not parse") from error
