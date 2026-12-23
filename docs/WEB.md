# The screens (`mda/web/`, WI-012)

Plan 5.12. Login, the inbox and uploads, the review screen (corrections, choices, confirmed
quantities, approve, hold, read again), page images. The CSV export is a later work item.

| File | What |
|---|---|
| `mda/screens.py` | what the screens show, read from the database: `review_screen`, `inbox_screen`, `page_file` |
| `mda/labels.py` | the Korean name of every code (one table; a test compares it with the enums) |
| `mda/web/views.py` | the request handlers |
| `mda/web/middleware.py` | the content security policy; 400 for a form that cannot be read |
| `mda/web/uploads.py`, `mda/web/logs.py` | where a large upload waits; the log of a 500 |
| `mda/web/templates/`, `mda/web/assets/` | HTML, one style sheet, one script |
| `mda/urls.py` | the URLs |

Tests: `tests/test_web_access.py` (login, CSRF, headers, images), `tests/test_web_review.py`
(contents, forms, refusals), `tests/test_web_process.py` (G3 and G4 over HTTP); helpers in
`tests/web_support.py`.

## Running it locally

Synthetic documents only. Use a data folder outside the repository and a secret key of your
own; the system checks refuse the development key without `MDA_DEBUG=1`.

```sh
export MDA_DATA_DIR=<absolute path of a folder> MDA_SECRET_KEY=<random text>
uv run mda load-master data/world/world.yaml      # creates the database; before any upload
uv run python manage.py createsuperuser           # an account (there is no account screen)
uv run python manage.py worker --config <file>    # reads what is uploaded (docs/JOBS.md)
uv run python manage.py runserver --noreload      # in another shell; http://127.0.0.1:8000/
```

It runs with `MDA_DEBUG` off. Master data loads into an empty database only, so load it
before the first upload; the inbox says so while there is none.

## URLs

Every URL needs a login (`LoginRequiredMiddleware`: the default is "login required") except
the login page and the two fixed files. A request without one goes to
`/login/?next=<path>`. The CSRF check comes first, so a POST without a token gets 403 whether
or not somebody is logged in.

| URL | Method | Name | Calls |
|---|---|---|---|
| `/` (`?page=<n>`) | GET | `inbox` | `screens.inbox_screen` |
| `/login/` (no login needed) | GET, POST | `login` | Django's `LoginView` |
| `/logout/` | POST | `logout` | Django's `LogoutView`; always ends at the login page |
| `/upload/` | POST | `upload` | `jobs.upload` |
| `/documents/<id>/` | GET | `review` | `screens.review_screen` |
| `/documents/<id>/edit/` | POST | `edit` | `review_writes.write_field_edit` |
| `/documents/<id>/choice/` | POST | `choice` | `review_writes.write_choice` |
| `/documents/<id>/confirmed-qty/` | POST | `confirmed-qty` | `review_writes.qty_from_text`, `write_confirmed_qty` |
| `/documents/<id>/approve/` | POST | `approve` | `ledger.approve` |
| `/documents/<id>/hold/` | POST | `hold` | `ledger.hold` |
| `/documents/<id>/reread/` | POST | `reread` | `jobs.reread` |
| `/documents/<id>/pages/<n>/` | GET | `page-image` | `screens.page_file` |
| `/assets/app.css`, `/assets/app.js` (no login needed) | GET | `stylesheet`, `script` | the two files, by name |

HEAD is answered where GET is. `tests/test_web_access.py` reads the patterns from the URL
configuration, so a new one is tested for the login at once.

## Forms

Besides `csrfmiddlewaretoken`. The document is in the URL; the actor is the logged-in user's
`username` and is never read from a form.

| Form | Fields |
|---|---|
| edit | `extraction_version`, `path`, `value` |
| choice | `extraction_version`, `kind` (`po`, `item`, `po_line`, `unit`), `target`, `value` (1 to 255 characters) |
| confirmed-qty | `extraction_version`, `line_id`, `qty` (ASCII digits, at most 32) |
| approve | `row_version`, `digest`, `reason` (may be missing or blank) |
| hold | `row_version`, `reason` |
| reread | `doc_type` (`delivery_note`, `purchase_order`; may be missing or empty, except from not_target) |
| upload | `files` (one or more) |

The hidden values are the ones the screen was drawn from: `review_screen` reads the values,
the reconciliation, the ledger, `row_version`, `digest` and the extraction version in one
read transaction (`read_snapshot`). A document kind is chosen with a re-read, not through
`choice`. Version fields are 1 to 18 ASCII digits.

A browser sends every line break of a form as CRLF, and drops line breaks in an `<input>` and
the first one in a `<textarea>`. So a value that holds a line break is corrected in a
`<textarea>`, every `<textarea>` starts with one line break of its own, and the views read CRLF
and CR as LF. A correction equal to the text in use now (the last correction, else the model's
value) but for its line breaks is that text sent back unchanged: the text in use is stored, to
the letter, so that no rule result moves (`write_field_edit(..., from_browser=True)`, compared
and written in one transaction; `run-case` does not ask for it). Any other value, and a reason,
is stored with its line breaks as LF. Changing only the kind of a line break is therefore not
possible on the screen.

## Answers

| What happened | Status | Screen |
|---|---|---|
| written, approved, held, queued again | 302 to the review screen | |
| uploaded | 302 to the inbox | |
| `AlreadyApproved` | 200 | the review screen with a notice |
| `Conflict` (approve, hold) | 409 | the review screen reconciled again now, a notice, and the reason still in its form |
| `NotApprovable`, `WriteRefused`, `RereadRefused`, a blank hold reason, a field that is missing or not usable (a version that is not a number, NUL) | 400 | the review screen with a notice (the reason stays) |
| `UploadRejected`, or text among the `files` | 400 | the inbox with the reason; no document |
| an upload before the master data is loaded | 503 | the inbox with a notice; no document (master data loads only into a database without one) |
| no such document or page | 404 | |
| no token | 403 | |
| the wrong method | 405 | |
| a POST to a URL of the table with a charset other than UTF-8 or a `Content-Length` that is no number; with the CSRF cookie, a form that does not parse (too large, no boundary); any request with an unknown host | 400 | |
| a URL that is not in the table, whatever the form (it is not read) | 404, or 301 to the URL with its final slash | |
| a reconciliation is needed and the master data is missing or was changed after loading | 503 | |

Everything but the 302 rows writes nothing.

## What the review screen shows

* Per field: the model's value, "모델이 적은 근거" (never marked as confirmed), the person's
  correction, the normalized value or its verdict.
* Per line: the order line it is linked to (ordered, initially received, price: master data),
  the rule results with their detail, the confirmed quantity. Results, candidates, the
  remaining quantity and the confirmed quantity are read from the reconciliation; no rule is
  computed again. The confirmed quantity is in the unit in effect (K19: a valid unit choice,
  else the document's unit). A line without a link shows its confirmed quantity too (K8, from
  `mda.reconcile.confirmed_quantity`) and that it is not allocated. R8's three quantities are
  worked out with the document's quantity, not the confirmed one (K18), and are named so.
* Under review the quantities are the ledger's now. An approved or held document shows its
  `DecisionSnapshot` under "승인 때" or "보류 때", with who, when and why, no form except the
  logout, and separately "지금 장부": the order line's approved sum, remaining and over
  quantity now (K15). It is never reconciled again.
* An outbound document shows its values, checks and summary and can be corrected, read again
  or held; its rules and its own layout are WI-015.
* The inbox's "어긋난 곳" is the number of `blocking` and `review_reasons` items of the
  summary (from the snapshot for a decided document), empty where there is no result.

## Headers, escaping, files

* On every response, redirects and error pages included: `Content-Security-Policy`
  (`default-src 'none'`; scripts, styles, images and forms from the application only; no
  frames), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`. The three middlewares
  that add them come first in `MIDDLEWARE`. No inline script or style.
* Text from documents, file names and reasons goes through autoescaping only, in element text
  and quoted attribute values; never into a URL, a style or a script (`docs/CHECKS.md`).
* Page images: `Page.image_path` is resolved inside the data folder's `pages/` (links
  followed) and refused outside it; the content type is PNG or JPEG by the stored bytes;
  `Cache-Control: private, no-store`. An uploaded PDF is not stored and not served.
* The script does the page turning and the zoom. Without it every page is shown and every
  form works.
* A 500 leaves its traceback on standard error (`LOGGING`, `mda/web/logs.py`): the path, the
  frames and the exceptions' types, without their messages, which can quote a document. No
  body, cookie or reason. `runserver` itself logs a line per request with its URL.
* `django.contrib.admin` and `staticfiles` are not installed: the admin would write statuses
  around `mda.ledger`.

## Not guarded

* The server is Django's `runserver` over plain HTTP, for one machine. The session cookie is
  `HttpOnly` and `SameSite=Lax` but not `Secure`. Do not open it to a network.
* Answers made before the first middleware do not have the three headers: `runserver`'s own (a
  request line that is too long, 414; one it cannot parse), and the 500 Django gives when it
  cannot build the request object, for a `Content-Type` with an encoded parameter in an unknown
  charset (`a*=nope''x`), with or without a login.
* A hold from an old screen of a document decided meanwhile (409), or an approval of one that was
  held or approved meanwhile (400, 200), shows the decision, and has no form left to keep the
  reason in: the text is lost.
* No limit on login attempts, no roles, no account screen.
* Someone with the machine's account or the database file.
* The size limit of an upload is checked before the files are read into memory, but Django
  has parsed the request by then: files over 2.5 MB are in its temporary folder (`TMPDIR`).
* A re-read has no `row_version`: from an old screen it queues the document again as it is
  now, and corrections made meanwhile stay with the old extraction version.
* Speed with many documents: the inbox reconciles every undecided document on its page, and
  each looks at all earlier documents (about 2.5 s for 50 rows with 61 documents under review
  on the development machine).
