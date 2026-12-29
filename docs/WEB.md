# The screens (`mda/web/`, WI-012)

Plan 5.12. Login, the inbox and uploads, the review screen (corrections, choices, confirmed
quantities, approve, hold, read again), page images, and the two CSV exports (plan 5.13). The
screen of a customer's order and its CSV are from WI-015.

| File | What |
|---|---|
| `mda/screens.py` | what the screens show, read from the database: `review_screen`, `inbox_screen`, `page_file` |
| `mda/exports.py` | the CSVs: `inbound_csv`, `outbound_csv` |
| `mda/exports_draft.py` | what a line of a customer's order gives to the CSV: `draft_line`, for the CSV and the screen |
| `mda/labels.py` | the Korean name of every code (one table; a test compares it with the enums), and what the outbound rules and reasons mean |
| `mda/web/views.py` | the request handlers |
| `mda/web/middleware.py` | the content security policy; 400 for a form that cannot be read |
| `mda/web/uploads.py`, `mda/web/logs.py` | where a large upload waits; the log of a 500 |
| `mda/web/templates/`, `mda/web/assets/` | HTML, one style sheet, one script |
| `mda/urls.py` | the URLs |

Tests: `tests/test_web_access.py` (login, CSRF, headers, images), `tests/test_web_review.py`
(contents, forms, refusals), `tests/test_web_process.py` (G3 and G4 over HTTP),
`tests/test_web_outbound.py` (the screen of a customer's order), `tests/test_exports.py` and
`tests/test_exports_outbound.py` (the CSVs: T-EXP, G1, G6, T-APR 4, 9 and 13),
`tests/test_browser.py` (T-E2E 1 to 6 in a Chromium); helpers in `tests/web_support.py` and `tests/browser_support.py`.

## Running it locally

The commands are in `README.md` ("빨리 해 보기"): the data folder and the secret key, the
master data, an account, the worker and the server. Synthetic documents only. Use a data folder
outside the repository and a secret key of your own; the system checks refuse the development
key without `MDA_DEBUG=1`. There is no account screen, so accounts are made on the command line.
Another port is `runserver --noreload <port>`.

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
| `/export/inbound.csv` (`?document=<id>`, may be repeated) | GET | `export-inbound` | `exports.inbound_csv` |
| `/export/outbound.csv` (the same) | GET | `export-outbound` | `exports.outbound_csv` |
| `/assets/app.css`, `/assets/app.js` (no login needed) | GET | `stylesheet`, `script` | the two files, by name |

HEAD is answered where GET is. `tests/test_web_access.py` reads the patterns from the URL
configuration, so a new one is tested for the login at once.

## Forms

Besides `csrfmiddlewaretoken`. The document is in the URL; the actor is the logged-in user's
`username` and is never read from a form.

| Form | Fields |
|---|---|
| edit | `extraction_version`, `row_version`, `path`, `value` |
| choice | `extraction_version`, `row_version`, `kind` (`po`, `item`, `po_line`, `unit`), `target`, `value` (1 to 255 characters) |
| confirmed-qty | `extraction_version`, `row_version`, `line_id`, `qty` (ASCII digits, at most 32) |
| approve | `row_version`, `digest`, `reason` (may be missing or blank) |
| hold | `row_version`, `reason` |
| reread | `doc_type` (`delivery_note`, `purchase_order`; may be missing or empty, except from not_target) |
| upload | `files` (one or more) |

The hidden values are the ones the screen was drawn from: `review_screen` reads the values,
the reconciliation, the ledger, `row_version`, `digest` and the extraction version in one
read transaction (`read_snapshot`). A document kind is chosen with a re-read, not through
`choice`. Version fields are 1 to 18 ASCII digits.

Edit, choice and confirmed-qty are refused like an approval when the document's `row_version`
is no longer the one on the screen; it is compared in the transaction that writes. What a value
means depends on the rest of the document: "9" typed beside "EA 단위로" would be 9 BOX after
another screen chose BOX, and a unit chosen, or a unit or item corrected, on a screen that does
not show a quantity entered meanwhile would give that quantity another meaning. So after any
write in between, the next one from the old screen is refused, even when the one in between
would not have mattered.

A browser sends every line break of a form as CRLF, and drops line breaks in an `<input>` and
the first one in a `<textarea>`. So a value that holds a line break is corrected in a
`<textarea>`, every `<textarea>` starts with one line break of its own, and the views read CRLF
and CR as LF. A correction equal to the text in use now (the last correction, else the model's
value) but for its line breaks is treated as that text sent back unchanged: the text in use is stored, to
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
| `WriteConflict` (edit, choice, confirmed-qty) | 409 | the review screen as it is now and a notice. Neither the value sent (it was meant for the old screen) nor a reason typed in another form is kept |
| `NotApprovable`, `WriteRefused`, `RereadRefused`, a blank hold reason, a field that is missing or not usable (a version that is not a number, NUL) | 400 | the review screen with a notice (the reason stays) |
| `UploadRejected`, or text among the `files` | 400 | the inbox with the reason; no document |
| an upload before the master data is loaded | 503 | the inbox with a notice; no document (master data loads only into a database without one) |
| no such document or page | 404 | |
| an export | 200 | the file, only its header row when nothing asked for is approved and of the file's route |
| an export with a `document` that is not a number of ASCII digits up to 2^63 - 1, the largest id (an empty one included) | 400 | |
| an export where an approved document's stored rows do not fit together, or its values are read otherwise than when it was approved | 500 | the reason; no file |
| no token | 403 | |
| the wrong method | 405 | |
| a POST to a URL of the table with a charset other than UTF-8 or a `Content-Length` that is no number; with the CSRF cookie, a form that does not parse (too large, no boundary); any request with an unknown host | 400 | |
| a URL that is not in the table, whatever the form (it is not read) | 404, or 301 to the URL with its final slash | |
| a reconciliation or an export is needed and the master data is missing or was changed after loading | 503 | |

Only the 302 rows write anything.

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
* A decided document's values are normalized again by the code as it is now. When they are not
  the ones it was decided on (`exports.values_as_decided` compares the SHA-256 of
  `doc_canonical` with the snapshot's `input_hashes.doc`), the screen says so above the summary,
  and an approved one has no link to a CSV. A document held after a failed read or as
  not_target shows no values and says nothing.
* The lines are in page order (page, place on the page), as in the rule results and the CSVs,
  also when the extraction lists them otherwise.
* The inbox's "어긋난 곳" is the number of `blocking` and `review_reasons` items of the
  summary (from the snapshot for a decided document), empty where there is no result.

### A customer's order (route outbound)

* Per line, beside the values: the customer's price list row that applies (price, its unit, the
  period, and in another unit than the base one the conversion and the price per base unit,
  rounded at the fourth decimal place where it does not end). `mda.reconcile_inputs.price_row`
  picks it, as it does for S9 and for the CSV. Without a row the line says that there is none
  for the issue date; when the customer or the item is not settled or the issue date is not
  read, it says that this is why none is looked for.
* Per line, "초안에 나갈 값": what the CSV holds or would hold, from the same function as the CSV
  (`mda.exports_draft.draft_line`): the quantity in the unit in effect, in the base unit with
  the conversion where that is another one, and the price list price per that unit (and that it
  was rounded). A unit a person chose that is not the document's is pointed out. While the item,
  the unit or the quantity is not settled it says which. A decided document shows it too; the
  title says that it is not exported when the document is held or its values are read otherwise
  than at the approval.
* The item and the unit can be chosen, values corrected; read again, approve and hold as for a
  delivery. There is no purchase order to choose, no confirmed and no remaining quantity.
* The header shows the name on the document beside the registered name of the customer S2 found
  by the business number, and says when they differ (white space aside). A model can misread
  one syllable of a name. It is shown only: no result, summary or digest changes.
* The buyer's fields are called "발주한 쪽", the order's own number "문서 번호(발주번호)". Each rule
  has a sentence on what it looks at, each item of the summary one on why it is there and, under
  review only, what to do (`labels.OUTBOUND_RULE_NOTES`, `OUTBOUND_REASON_NOTES`,
  `OUTBOUND_REASON_TODOS`). Beside the approval stands what
  it means: the document can be exported as a draft; nothing is registered and no quantity
  changes. In the re-read form the kind `delivery_note` is called "입고 문서(납품받은 문서)".
* A document that became an order through a `doc_type` choice may have older `po` and `po_line`
  choices and confirmed quantities. The choices are listed: an invalid one as "무효가 된 선택", a
  valid `po` one as not used by any rule (K55). The quantities are not shown; nothing uses them.

## The inbound CSV

One row per line of every approved document whose decided route is inbound, in upload order,
then line order (page, place on the page). UTF-8 with a BOM, CRLF, every cell quoted. The
status approved is a condition of the query; an id of a document that is not approved, or of
none, adds no row and is not reported. Everything is read in one read transaction; the rows are
turned into text after it, and the whole file is there before anything is sent. Nothing is
written.

| Column | From |
|---|---|
| `doc_id` | the document's id (the number in its URL) |
| `doc_number`, `issue_date`, `supplier_biz_no`, `supplier_name` | the document's normalized values, corrections included |
| `po_number`, `po_line_no` | the snapshot's `links[].po_line` |
| `item_code` | the snapshot's R5 `detail.item` (our code) |
| `doc_item_code`, `item_name`, `doc_unit`, `doc_qty`, `doc_unit_price`, `line_amount` | the line's normalized values, corrections included |
| `confirmed_qty` | the snapshot's `links[].confirmed_qty` |
| `base_unit` | master data: the item's |
| `confirmed_qty_base` | `Allocation.qty_base` |
| `remaining_before_base` | the snapshot's `links[].remaining_before` |
| `over_qty_base` | max(`Allocation.qty_base` - `links[].remaining_before`, 0) |
| `po_unit_price` | master data: the order line's |
| `summary_state`, `review_reasons` | the snapshot's summary; each reason is `code:rule:line_id` (empty where it has none), joined with `; ` |
| `approve_reason`, `approved_by`, `approved_at` | the approval's event; the time is ISO 8601 with the offset of `TIME_ZONE`, to the second |

* The quantities are the approval's (K35): a later approval of the same order line changes no
  row. The export reconciles nothing and does not read the ledger as it is now; the over
  quantity of an order line today is on the screens only.
* Units: `confirmed_qty` is in the unit in effect (K19). Where a person chose the unit, that is
  not `doc_unit`, which stays the document's. `po_unit_price` is per the order line's unit and
  `doc_unit_price` per the document's. 5.13 has no column for either unit; compare quantities
  in the `_base` columns.
* A value that the document does not have, that is covered, or whose evidence is another value (5.4: not
  read) is empty; the line's `needs_check` reason stays. One that did not normalize is given as
  written, as text; a unit nobody knows likewise.
* The values are the approval's. Before a document gives a row, `values_as_decided` compares its
  normalized values with the hash in the decision's snapshot. After a change of the
  normalization that gives this document other values than the person approved there is no file
  with it (`ExportRefused`, 500); the other documents can still be exported by id. This holds
  for both files.
* An approved document whose decided route is not_target is refused in both files; one of the
  other file's route is left out.
* An approved document must have one link and one allocation for each of its lines, with the same
  order line and quantity, one approval event with this document's snapshot, a snapshot whose
  digests agree and whose summary is not blocked, and a reason where the summary needs one.
  Otherwise there is no file at all, not one with a row missing. Such rows exist only when the
  database was written around `mda.ledger`; the other documents can still be exported by id.
* `cell_text` is the only way into a cell. A number of the code's own (`int`, `Fraction`) is
  written as digits. Every text, whether from the document, a person or the master data, gets a
  `'` in front of the whole cell when, past leading white space and control and format
  characters (Unicode Cc and Cf), it begins with `=`, `+`, `-` or `@`, or when a tab or CR is among
  the characters looked past. LibreOffice drops a leading NUL and would run the formula after
  it. So `-5` typed as an amount comes out as `'-5`.
* A line's note (비고) has no column in 5.13. G6 looks at the note on the screen and at the
  other texts in the file.
* `tests/test_exports.py::test_texp7_no_cell_becomes_a_formula` turns the file into an xlsx with
  LibreOffice, where it is installed, and finds no formula cell; the same file without the
  guard gives some. `test_texp7_nor_after_characters_that_are_dropped` does the same with
  control and format characters in front. It was not opened in Excel itself. Full-width `＝`, `＋`, `－`, `＠` get no
  `'` (5.13 names the ASCII ones).

## The outbound CSV

A draft of the order to register: `export/outbound.csv`, one row per line of every approved
document whose decided route is outbound. The form of the file, the order of the rows, the
cells, the ids and the checks of the values are those of the inbound CSV; the columns are K56's.

| Column | From |
|---|---|
| `doc_id` | the document's id |
| `doc_number`, `issue_date` | the document's normalized values, corrections included |
| `customer_biz_no`, `customer_name` | the same of the document's buyer: `buyer_biz_no`, `buyer_name` (the name as on the document, not the registered one) |
| `line_no` | the line's place in the document (page, place on the page), from 1 |
| `item_code` | the snapshot's S5 `detail.item` (our code) |
| `customer_item_code`, `item_name`, `spec` | the line's normalized `item_code`, `item_name`, `spec` |
| `unit` | the snapshot's S7 `detail.unit`: the unit in effect, also where a person chose it |
| `qty` | the line's normalized quantity |
| `base_unit` | master data: the item's |
| `qty_base` | `qty` times the conversion of `unit` |
| `doc_unit_price`, `amount` | the line's normalized values |
| `list_unit_price` | master data: the price of the row `price_row` picks for the customer, the item and the issue date, turned into a price per `unit`; rounded half up at the fourth decimal place when it does not end |
| `due_date`, `delivery_place` | the document's normalized values |
| `summary_state`, `review_reasons`, `approve_reason`, `approved_by`, `approved_at` | as in the inbound CSV |

* A line in `review_reasons` is its line id (`p2-1`: page 2, first line there), as on the screen.
  It is not the number in `line_no`.
* `list_unit_price` is empty when the issue date was not read or no row applies. It is there also
  when the document's own price was not read. It has to agree with S9 in the snapshot, or there
  is no file: the row's price per base unit equals `ref_unit_price_base` where S9 compared (both
  left out beyond 500 digits, `docs/RECONCILE.md`), S9 HUMAN has no row, and S9 NA without a
  reference has an issue date or a document price that was not read.
* `doc_unit_price` is per the document's unit. Where a person chose the unit the price was
  compared as one per that unit (K19), so the two price columns are then both per `unit`.
* Refused, with no file: a document with links or allocations (the contract refuses to read a
  snapshot of an order with links at all), a line whose S5 or S7 is not MATCH, S2 other than
  MATCH, a blocked summary, no lines, a quantity not read or 0, a missing reason, other than one
  approval event.
* `tests/test_exports_outbound.py::test_texp7_no_cell_becomes_a_formula` does LibreOffice's check
  for this file.

## In a browser

`tests/test_browser.py` (marker `browser`, `docs/CI.md`) starts the server and the worker as
processes on a temporary data folder and does the scenes `data/demo/scene-1` to `scene-6`, clean
and scan, by the screens alone, with the stored answers of `tests/replay/`. Every visit ends with
no console error (a policy violation is one), no request to anywhere but the server, and no
screen wider than 1,280 pixels. It also turns and zooms the pages, downloads the CSV through
its links, and sends a note of several lines back unchanged. It types and chooses values
without sending them and presses "승인", for a delivery and for a customer's order.

Scene 6 compares every column of the outbound CSV that comes from the document or the master
data with what the screen showed. Only these are also compared with something that is not the
application's: `customer_item_code`, `qty`, `unit`, `doc_unit_price` and `amount` of each line
with values read by eye from the page image; `list_unit_price` with the price list in the
scene's own file, whose row is looked up by `customer_biz_no`, `item_code` and `unit`; and
`line_no` with 1 and 2. The others (`doc_number`, `issue_date`, `due_date`, `delivery_place`,
`customer_name`, `item_name`, `spec`, `qty_base`, `base_unit`) are compared inside the
application only. The last screen of each scene is
kept as `scene-<n>-<level>.png` in the test's temporary folder.

The watch covers every window and each step of a redirect, and the browser reaches no address
but 127.0.0.1. Not seen: a download that starts and never ends (Playwright's wait for its end
has no limit; the wait for its start has 30 s), and warnings on the console.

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
* The script does the page turning and the zoom, and it holds back "승인" while a field of
  another form differs from what the screen was drawn with: a correction, a choice, a confirmed
  quantity, the document kind of a re-read or the reason of a hold, typed or chosen but not
  sent. It then sends nothing, names the fields in a notice after the approval form and moves the focus to the
  first. Once they are sent or put back the notice goes and the approval works; the reason of a
  hold has to be emptied or put back, because sending it holds the document. It stops no other button. Without the script every page is shown and every form works.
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
* A button pressed twice sends the form twice. For edit, choice, confirmed-qty and hold the
  second answer is a 409 that says nothing was written, though the first was. The screen under
  the notice shows what the first one wrote.
* Normalized values are not kept with a decision, only their hash. After a change of the
  normalization that gives a decided document other values, the CSVs refuse it and its screen
  says that the values shown are read otherwise than at the decision; what the person saw then
  cannot be shown again (the rule results, the links, the confirmed and the allocated quantities
  can: they come from the `DecisionSnapshot` and the `Allocation` rows). The hash is over
  `doc_canonical`, so a change of that form alone has the same effect. How a value is written on
  the screen or in a cell is not in it. The document's row in another document's `prior` still
  uses the values as they are read now, and nothing says so.
* A document under review that is read again and fails, also when the cost cap or the key is
  what stops the call, becomes read_failed: its earlier values are no longer shown or usable,
  and only a re-read that succeeds or a hold is left (K26).
* Without the script nothing holds back an approval over a value that was typed or chosen and
  not sent: the document is approved with the earlier value.
* Each form sends its own field only. "고치기" on one field drops what was typed in the others
  and not sent; the screen that follows shows their earlier values.
* A re-read has no `row_version`: from an old screen it queues the document again as it is
  now, and corrections made meanwhile stay with the old extraction version.
* Speed with many documents: the inbox reconciles every undecided document on its page, and
  each looks at all earlier documents and the later approved ones (about 2.5 s for 50 rows with 61 documents under review
  on the development machine).
