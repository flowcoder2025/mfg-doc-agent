"""Who reaches what (``docs/WEB.md``): login on every URL (T-WEB 1), the CSRF token on every
POST (T-WEB 2), the response headers on every kind of response (T-WEB 5), page images, the
two fixed files, and nothing changed by a GET.

The URLs are read from the URL configuration, so a new pattern is in these tests at once.
"""

import io
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.template import engines
from django.template.backends.django import DjangoTemplates
from django.test import Client, override_settings
from django.urls import URLPattern, URLResolver, get_resolver
from django.urls.converters import IntConverter
from django.urls.resolvers import RoutePattern
from mdcontract.enums import DocStatus

from mda import ledger
from mda.jobs import upload
from mda.ledger import approve, hold
from mda.master import load_master
from mda.models import Document, Page
from mda.pages import UploadFile
from mda.review_inputs import review_view
from mda.web import views
from mda.web.logs import WithoutValues
from mda.web.middleware import CONTENT_SECURITY_POLICY
from tests.case_builders import other_doc, read_given
from tests.ledger_builders import REASON, counts, fresh, initial, note, read_note
from tests.reconcile_builders import world
from tests.samples import A4, jpeg, make_pdf, png
from tests.web_support import failed_read, open_review, page_of, reviewer
from tools.repo_rules.common import REPO_ROOT
from tools.repo_rules.templates import template_files

NO_LOGIN: Final = frozenset({"login/", "assets/app.css", "assets/app.js"})
"""The only URLs that answer without a login."""

POST_ONLY: Final = frozenset(
    {
        "upload/",
        "documents/<int:document_id>/edit/",
        "documents/<int:document_id>/choice/",
        "documents/<int:document_id>/confirmed-qty/",
        "documents/<int:document_id>/approve/",
        "documents/<int:document_id>/hold/",
        "documents/<int:document_id>/reread/",
    }
)
"""The URLs that change a document or make one."""


def routes(
    entries: "list[URLPattern | URLResolver] | None" = None, prefix: str = ""
) -> Iterator[tuple[str, str]]:
    """(route, a URL of it) of every pattern in the URL configuration: 1 for an integer. A
    converter or pattern kind not known here fails the test instead of being left out."""
    for entry in get_resolver().url_patterns if entries is None else entries:
        assert isinstance(entry.pattern, RoutePattern), entry
        route = prefix + str(entry.pattern)
        if isinstance(entry, URLResolver):
            yield from routes(entry.url_patterns, route)
            continue
        assert all(type(c) is IntConverter for c in entry.pattern.converters.values()), route
        yield route, "/" + re.sub("<int:[a-z_]+>", "1", route)


def everything() -> tuple[object, ...]:
    """What a request could change: the rows, statuses and page files."""
    files = sorted(str(p) for p in Path(settings.DATA_DIR).rglob("*") if "sqlite3" not in p.name)
    documents = list(Document.objects.order_by("id").values_list("id", "status", "row_version"))
    return counts(), documents, files


def test_the_url_lists_name_real_routes() -> None:
    found = {route for route, _ in routes()}
    assert len(found) == len(list(routes())) == 16
    assert found >= NO_LOGIN | POST_ONLY


def test_tweb1_every_url_needs_a_login(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-W1"))
    assert document.pk == 1  # the URLs below name a real document and page
    before = everything()
    for route, url in routes():
        for method in ("get", "post", "head", "put"):
            response = getattr(Client(), method)(url)
            if route in NO_LOGIN:
                assert response.status_code in {200, 405}, (method, url)
                continue
            assert response.status_code == 302, (method, url)
            assert response["Location"] == f"/login/?next={url}", (method, url)
            assert response.content == b""
    assert everything() == before
    assert Session.objects.count() == 0


def test_tweb2_a_post_without_the_token_is_refused(app_db: Path) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-W2"))
    client = reviewer(enforce_csrf_checks=True)
    page = open_review(client, document.pk)
    before = everything()
    posts = [url for route, url in routes() if route in POST_ONLY] + ["/logout/", "/login/"]
    for url in posts:
        response = client.post(url, {"files": "x", "reason": REASON})
        assert response.status_code == 403, url
        assert "아무것도 저장하지 않았습니다" in response.content.decode()
        assert "<style" not in response.content.decode()
    assert everything() == before
    # The same client with the form as the page gave it goes through.
    form = page.form("/approve/")
    without = {name: value for name, value in form.items() if name != "csrfmiddlewaretoken"}
    assert client.post(f"/documents/{document.pk}/approve/", without).status_code == 403
    assert client.post(f"/documents/{document.pk}/approve/", form).status_code == 302
    assert fresh(document).status == DocStatus.APPROVED.value


def test_tweb2_a_stranger_without_a_token_gets_403(app_db: Path) -> None:
    """The CSRF check comes before the login one: neither a login nor a token."""
    load_master(world(), initial())
    read_note(note(60, "TS-W4"))
    before = everything()
    no_cookie, cookie = (Client(enforce_csrf_checks=True) for _ in range(2))
    cookie.get("/login/")
    assert "csrftoken" in cookie.cookies
    for client in (no_cookie, cookie):
        for route, url in routes():
            if route in POST_ONLY:
                assert client.post(url, {"reason": REASON}).status_code == 403, url
    assert everything() == before


BAD_BODIES: Final = {
    "multipart charset": ("multipart/form-data; boundary=b; charset=hex", None),
    "multipart escape": ("multipart/form-data; boundary=b; charset=unicode_escape", None),
    "form charset": ("application/x-www-form-urlencoded; charset=euc-kr", None),
    "form codec": ("application/x-www-form-urlencoded; charset=hex", None),
    "form length": ("application/x-www-form-urlencoded", "abc"),
    "form long length": ("application/x-www-form-urlencoded", "9" * 5000),
    "multipart length": ("multipart/form-data; boundary=b", "abc"),
    "multipart negative": ("multipart/form-data; boundary=b", "-5"),
    "no boundary": ("multipart/form-data", None),
}
FIELD_BODY: Final = b'--b\r\nContent-Disposition: form-data; name="reason"\r\n\r\nx\r\n--b--\r\n'


@pytest.mark.parametrize("name", BAD_BODIES)
@pytest.mark.parametrize("logged_in", [True, False])
def test_a_body_that_does_not_parse_is_400_with_the_headers(
    app_db: Path, name: str, logged_in: bool
) -> None:
    """With the CSRF cookie, as in a browser: the CSRF check reads the body, and Django's own
    error pages would read it again."""
    load_master(world(), initial())
    read_note(note(60, "TS-W6"))
    client = reviewer(enforce_csrf_checks=True) if logged_in else Client(enforce_csrf_checks=True)
    client.raise_request_exception = False
    client.get("/" if logged_in else "/login/")
    assert "csrftoken" in client.cookies
    content_type, length = BAD_BODIES[name]
    body = b"reason=x" if content_type.startswith("application/") else FIELD_BODY
    before = everything()
    statuses = dict.fromkeys(("/documents/1/hold/", "/upload/", "/login/", "/logout/"), 400)
    # No view is chosen for these, so nobody reads the form: not the error page either.
    statuses |= {"/none/": 404, "/documents/1/none/": 404, "/upload": 301, "/documents/1/hold": 301}
    for url, status in statuses.items():
        if length is None:
            response = client.generic("POST", url, body, content_type)
        else:
            response = client.generic("POST", url, body, content_type, CONTENT_LENGTH=length)
        assert response.status_code == status, url
        assert _headers(response) == (CONTENT_SECURITY_POLICY, "DENY", "nosniff"), url
        if status != 301:
            text = {400: "요청을 읽을 수 없습니다", 404: "찾는 문서나 화면이 없습니다"}[status]
            assert text in response.content.decode()
    assert everything() == before


def _documents_in_every_state() -> dict[str, Document]:
    view_of = review_view
    found = {
        "review": read_note(note(120, "TS-S1")),
        "not_target": read_given(other_doc(), shade=9001),
        "read_failed": failed_read(9002),
        "approved": read_note(note(1, "TS-S2")),
        "held": read_note(note(1, "TS-S3")),
        "queued": upload([UploadFile("a.png", png(shade=9003))], actor="tester"),
    }
    approving = view_of(found["approved"].pk)
    assert approving.digest is not None
    approve(found["approved"].pk, approving.row_version, approving.digest, None, "tester")
    hold(found["held"].pk, view_of(found["held"].pk).row_version, REASON, "tester")
    for status, document in found.items():
        assert fresh(document).status == status
    return found


def test_every_form_that_posts_carries_the_token_and_nothing_is_inline(app_db: Path) -> None:
    load_master(world(), initial())
    client = reviewer()
    urls = [f"/documents/{d.pk}/" for d in _documents_in_every_state().values()] + ["/"]
    pages = [page_of(client.get(url).content) for url in urls]
    pages += [page_of(Client().get("/login/").content), page_of(client.get("/none/").content)]
    posting = 0
    for page in pages:
        for form in page.forms():
            assert form.method == "post", form
            assert form.fields.get("csrfmiddlewaretoken"), form
            assert form.action.startswith("/"), form
            posting += 1
        # CSP (3.6): no inline script or style, nothing from elsewhere.
        assert page.find("style") == []
        for element in page.elements:
            assert not [name for name in element.attrs if name.startswith("on") or name == "style"]
            for name in ("src", "href", "action"):
                assert element.attrs.get(name, "/").startswith(("/", "#", "?")), element
        assert all(
            e.attrs.get("src") == "/assets/app.js" and not e.text for e in page.find("script")
        )
    assert posting > 30


def test_a_get_changes_nothing(app_db: Path) -> None:
    load_master(world(), initial())
    read_note(note(60, "TS-W3"))
    client = reviewer()
    before = everything()
    for route, url in routes():
        status = client.get(url).status_code
        assert status == (405 if route in POST_ONLY or route == "logout/" else 200), url
    assert everything() == before


# --- T-WEB 5: headers on every kind of response ----------------------------------------------


def _headers(response: object) -> tuple[str | None, str | None, str | None]:
    headers = getattr(response, "headers", {})
    return (
        headers.get("Content-Security-Policy"),
        headers.get("X-Frame-Options"),
        headers.get("X-Content-Type-Options"),
    )


def test_tweb5_the_three_headers_are_on_every_response(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_master(world(), initial())
    document = read_note(note(120, "TS-W5"))
    client = reviewer()
    client.raise_request_exception = False
    strict = reviewer(enforce_csrf_checks=True)
    here = f"/documents/{document.pk}/"
    stale = {"row_version": "99", "digest": "0" * 64, "reason": REASON}
    multipart = "multipart/form-data; boundary=b; charset=hex"
    answers = {
        "inbox": (client.get("/"), 200),
        "review": (client.get(here), 200),
        "image": (client.get(f"{here}pages/1/"), 200),
        "css": (Client().get("/assets/app.css"), 200),
        "js": (Client().get("/assets/app.js"), 200),
        "login": (Client().get("/login/"), 200),
        "to the login": (Client().get(here), 302),
        "csrf": (strict.post(f"{here}hold/"), 403),
        "not found": (client.get("/none/"), 404),
        "no such document": (client.get("/documents/99/"), 404),
        "without the slash": (client.get("/documents/1"), 301),
        "method": (client.get(f"{here}hold/"), 405),
        "bad form": (client.post(f"{here}hold/", {}), 400),
        "bad charset": (client.generic("POST", f"{here}hold/", b"--b--", multipart), 400),
        "bad multipart": (
            client.post(f"{here}hold/", b"", content_type="multipart/form-data"),
            400,
        ),
        "bad host": (client.get("/", HTTP_HOST="elsewhere.example"), 400),
        "conflict": (client.post(f"{here}approve/", stale), 409),
        "back": (client.post(f"{here}hold/", {"row_version": "2", "reason": REASON}), 302),
    }

    def broken(page: int = 1) -> None:
        raise RuntimeError("planted")

    monkeypatch.setattr(views, "inbox_screen", broken)
    answers["error"] = (client.get("/"), 500)
    for name, (response, status) in answers.items():
        assert response.status_code == status, name
        assert _headers(response) == (CONTENT_SECURITY_POLICY, "DENY", "nosniff"), name
    assert "planted" not in answers["error"][0].content.decode()
    assert "script-src 'self'" in CONTENT_SECURITY_POLICY
    assert "unsafe" not in CONTENT_SECURITY_POLICY


# --- the login ---------------------------------------------------------------------------------


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
def test_login_and_logout(app_db: Path) -> None:
    load_master(world(), initial())
    User.objects.create_user("reviewer", password="a-test-password")
    client = Client(enforce_csrf_checks=True)
    form = page_of(client.get("/login/?next=/documents/1/").content).form("/login/")
    assert form["next"] == "/documents/1/"
    wrong = client.post("/login/", form | {"username": "reviewer", "password": "no"})
    assert wrong.status_code == 200
    assert "맞지 않습니다" in wrong.content.decode()
    nul = client.post("/login/", form | {"username": "a\0b", "password": "\0"})
    assert nul.status_code == 200
    right = {"username": "reviewer", "password": "a-test-password"}
    assert client.post("/login/", form | right)["Location"] == "/documents/1/"
    inbox = page_of(client.get("/").content)
    assert client.post("/logout/", inbox.form("/logout/"))["Location"] == "/login/"
    assert client.get("/")["Location"] == "/login/?next=/"
    # Django's own check of ``next``: another site is not followed.
    client = Client()
    away = client.post("/login/", right | {"next": "https://elsewhere.example/"})
    assert away["Location"] == "/"
    cookie = client.cookies["sessionid"]
    assert (cookie["httponly"], cookie["samesite"]) == (True, "Lax")


def test_logout_always_ends_at_the_login(app_db: Path) -> None:
    for following in ("/logout/", "/", "https://elsewhere.example/"):
        client = reviewer()
        client.raise_request_exception = False
        response = client.post("/logout/", {"next": following})
        assert (response.status_code, response["Location"]) == (302, "/login/"), following
        assert client.get("/")["Location"] == "/login/?next=/"
        response = reviewer().post(f"/logout/?next={following}")
        assert (response.status_code, response["Location"]) == (302, "/login/"), following


# --- what an error leaves in the log ----------------------------------------------------------


def test_an_error_is_logged_without_the_texts(
    app_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_master(world(), initial())
    document = read_note(note(60, "TS-LOG"))
    Document.objects.filter(pk=document.pk).update(original_name="문서의 글")
    client = reviewer()
    client.raise_request_exception = False
    out = io.StringIO()
    (handler,) = logging.getLogger("django.request").handlers
    assert isinstance(handler, logging.StreamHandler)
    monkeypatch.setattr(handler, "stream", out)

    def broken(doc_id: int, row_version: int, reason: str, actor: str) -> None:
        try:
            raise ValueError(f"{Document.objects.get(pk=doc_id).original_name}, {reason}")
        except ValueError as error:
            raise RuntimeError(reason) from error

    monkeypatch.setattr(ledger, "hold", broken)
    url = f"/documents/{document.pk}/hold/"
    fields = {"row_version": "2", "reason": "비밀 사유"}
    assert client.post(url, fields).status_code == 500
    text = out.getvalue()
    assert f"Internal Server Error: {url}" in text
    assert "mda/web/views.py" in text  # where it came from
    assert "in broken" in text
    assert "RuntimeError" in text
    assert "ValueError" in text
    cookie = client.cookies["sessionid"].value
    for secret in ("비밀 사유", "문서의 글", cookie, "sessionid"):
        assert secret not in text
    # Nothing for what is refused in the ordinary way.
    out.truncate(0)
    monkeypatch.undo()
    monkeypatch.setattr(handler, "stream", out)
    assert client.post(url, {"reason": "비밀 사유"}).status_code == 400
    assert client.get("/none/").status_code == 404
    assert out.getvalue().strip("\0") == ""


def test_the_log_ends_for_causes_that_go_round() -> None:
    one, two = ValueError("하나"), RuntimeError("둘")
    one.__cause__, two.__cause__ = two, one
    text = WithoutValues().formatException((ValueError, one, None))
    assert (text.count("ValueError"), text.count("RuntimeError")) == (1, 1)


# --- page images -------------------------------------------------------------------------------


def test_page_images_are_png_or_jpeg_from_the_page_folder(app_db: Path) -> None:
    client = reviewer()
    pdf = make_pdf([A4])
    for files, content_type in (
        ([UploadFile("a.pdf", pdf)], "image/png"),
        ([UploadFile("a.png", jpeg(shade=1))], "image/jpeg"),  # by its bytes, not its name
        ([UploadFile("a.jpg", png(shade=2))], "image/png"),
    ):
        document = upload(files, actor="tester")
        response = client.get(f"/documents/{document.pk}/pages/1/")
        assert response.status_code == 200
        assert response["Content-Type"] == content_type
        assert response["Cache-Control"] == "private, no-store"
        stored = app_db / Page.objects.get(document=document).image_path
        assert response.content == stored.read_bytes()
        assert not response.content.startswith(b"%PDF")
    huge = 2**70
    for url in (
        "/documents/1/pages/2/",
        "/documents/1/pages/0/",
        f"/documents/1/pages/{huge}/",
        f"/documents/{huge}/pages/1/",
        f"/documents/{huge}/",
        f"/documents/{'9' * 5000}/",
        "/documents/1/pages/..%2f..%2fmda.sqlite3/",
        "/documents/1/pages/p1.png",
    ):
        assert client.get(url).status_code == 404, url


def test_a_page_path_is_kept_inside_the_page_folder(app_db: Path) -> None:
    # The database's own path is not trusted either: outside the folder, through a link, or
    # a file that is no image.
    client = reviewer()
    document = upload([UploadFile("a.png", png(shade=3))], actor="tester")
    row = Page.objects.get(document=document)
    outside = app_db.parent / "outside.png"
    outside.write_bytes(png(shade=4))
    folder = (app_db / row.image_path).parent
    (folder / "link.png").symlink_to(outside)
    (folder / "source.pdf").write_bytes(make_pdf([A4]))
    (app_db / "beside.png").write_bytes(png(shade=5))
    inside = folder.relative_to(app_db)
    url = f"/documents/{document.pk}/pages/1/"
    assert client.get(url).status_code == 200
    for path in (
        "../outside.png",
        str(outside),
        f"{inside}/../../../outside.png",
        f"{inside}/link.png",
        f"{inside}/source.pdf",
        f"{inside}/missing.png",
        "beside.png",
        "mda.sqlite3",
        str(inside),
    ):
        Page.objects.filter(pk=row.pk).update(image_path=path)
        assert client.get(url).status_code == 404, path


# --- the two fixed files -------------------------------------------------------------------------


def test_the_fixed_files_come_without_debug(app_db: Path) -> None:
    assert settings.DEBUG is False
    assert "django.contrib.staticfiles" not in settings.INSTALLED_APPS
    assert "django.contrib.admin" not in settings.INSTALLED_APPS
    for name, content_type in (
        ("app.css", "text/css; charset=utf-8"),
        ("app.js", "text/javascript; charset=utf-8"),
    ):
        response = Client().get(f"/assets/{name}")
        assert response["Content-Type"] == content_type
        assert response.content == (views.ASSETS / name).read_bytes()
        assert b"http" not in response.content  # nothing from elsewhere
    assert Client().get("/assets/../settings.py").status_code == 404
    assert Client().get("/assets/views.py").status_code == 404


def test_the_script_writes_no_html() -> None:
    script = (views.ASSETS / "app.js").read_text(encoding="utf-8")
    assert "textContent" in script
    for way in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert way not in script


def test_the_escaping_checks_have_something_to_look_at() -> None:
    """The template checks (``tests/structure``) pass on an empty repository too."""
    (engine,) = engines.all()
    assert isinstance(engine, DjangoTemplates)
    assert engine.engine.autoescape is True
    assert "mda/web/templates/_fields.html" in template_files(REPO_ROOT)
