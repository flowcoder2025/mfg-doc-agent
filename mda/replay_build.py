"""Build replay records (``tests/replay/<key>.json``) from an ``extract-batch`` run.

    uv run python -m mda.replay_build <batch folder> <run folder> [--store DIR] [--replace]

The batch folder is the input that was given to ``mda extract-batch``
(``<doc_id>/p<n>.png``) and the run folder its output, made with the external
extractor. For each document whose ``raw-<doc_id>.json`` records at least one
provider call, the last call (the one whose answer the extractor kept) becomes one
record, with ``mda.extract.replay.make_record`` and ``write_record`` (docs/REPLAY.md):

* the key comes from the batch's page bytes, which must be the bytes the
  extractor received (their SHA-256 must equal the page hashes in ``run.json``);
  an image larger than the request's box was scaled only in the request, so the
  key is the same whatever the configuration's ``max_long_edge``;
* ``outcome`` is the provider layer's classification of that call (``provider_outcome``):
  for a call it took (``success``, or ``malformed`` from the shared checks) with a
  complete message, ``mda.extract.provider_anthropic.classify`` on it (``success``
  also when the shared post-processing then found the text malformed: replaying
  runs that post-processing again); otherwise the raw file's outcome (a timeout, a
  transport or HTTP error, a stream cut before ``message_stop``);
* ``model_output_text`` is the text of the message's text blocks
  (``mda.extract.provider_anthropic.response_text``), ``raw_response`` the
  message body, ``usage`` its token counts, ``provider_meta`` the configuration's
  host and the message's model (the request id is not in the body: null);
* ``detail`` is the document's failure detail when the run recorded the same
  failure kind, otherwise null.

A document without a recorded call (a cost cap, for example) is skipped and
named. An existing record is not overwritten unless ``--replace`` is given.
Exit code 0 when every document was written or skipped as described, 1 on a
problem (nothing more is written after it), 2 on bad arguments.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from mdcontract.enums import FailureKind, RunCommand
from mdcontract.layout import batch_doc_dir, load_raw_responses, load_run_dir, page_files
from mdcontract.run import RawAttempt, RunOutput
from pydantic import JsonValue

from mda.config import DEFAULT_REPLAY_DIR, REPO_ROOT, ExtractorKind
from mda.digest import sha256_hex
from mda.extract import ProviderMeta
from mda.extract.provider_anthropic import base_url_host, classify, flat_usage, response_text
from mda.extract.replay import RecordedOutcome, make_record, record_path, write_record


class BuildError(RuntimeError):
    pass


def _external_host(run: RunOutput) -> tuple[str, str]:
    """The provider host and model id of an external run, or ``BuildError``."""
    if run.run.command is not RunCommand.EXTRACT_BATCH:
        raise BuildError("the run folder is not an extract-batch run")
    config = run.run.config
    if config.get("extractor") != ExtractorKind.EXTERNAL.value:
        raise BuildError("the run did not use the external extractor")
    base_url = config.get("base_url")
    model_id = config.get("model_id")
    if not isinstance(base_url, str) or not isinstance(model_id, str):
        raise BuildError("the run's configuration has no base_url or model_id")
    try:
        return base_url_host(base_url), model_id
    except ValueError as error:
        raise BuildError(f"base_url: {error}") from error


def _pages(batch_dir: Path, run: RunOutput, ident: str) -> list[bytes]:
    pages = [p.read_bytes() for p in page_files(batch_doc_dir(batch_dir, ident))]
    recorded = [h.sha256 for h in run.run.pages if h.doc == ident]
    if [sha256_hex(p) for p in pages] != recorded:
        raise BuildError(
            f"{ident}: the batch pages are not the pages the extractor received (run.json)"
        )
    return pages


# Outcomes of a call whose complete answer the provider layer took: ``success``,
# or ``malformed`` when the run's shared checks then refused its text.
TAKEN = frozenset({"success", "malformed"})


def provider_outcome(attempt: RawAttempt) -> str:
    """How the provider layer classified the call. For a call whose answer it took
    (``success``, or ``malformed`` from the shared checks) and whose body is a
    complete message, ``classify`` on that message. Every other call keeps the raw
    file's outcome: a timeout, an HTTP or transport error, and a stream that ended
    without ``message_stop`` (``provider_error``, even with a complete-looking
    message), so none of them is replayed as a success."""
    outcome = attempt.outcome
    recorded = outcome.value if isinstance(outcome, FailureKind) else outcome
    body = attempt.body
    complete = isinstance(body, dict) and body.get("type") == "message" and body.get("stop_reason")
    if complete and recorded in TAKEN:
        return classify(body).outcome
    return recorded


def _record_parts(
    attempt: RawAttempt, host: str, model_id: str
) -> tuple[str, JsonValue, dict[str, int] | None, ProviderMeta]:
    body = attempt.body
    text = response_text(body)
    usage: dict[str, int] | None = None
    model = model_id
    if isinstance(body, dict):
        found = flat_usage(body.get("usage"))
        usage = found or None
        reported = body.get("model")
        model = reported if isinstance(reported, str) else model_id
    return text, body, usage, ProviderMeta(host, model, None)


def build_records(
    batch_dir: Path, run_dir: Path, store_dir: Path, *, replace: bool
) -> tuple[list[str], list[str]]:
    """Write the records; return the lines written and the lines skipped."""
    try:
        run = load_run_dir(run_dir)
        raws = {r.doc: r for r in load_raw_responses(run_dir)}
    except (OSError, ValueError) as error:
        raise BuildError(f"run folder: {error}") from error
    host, model_id = _external_host(run)
    written: list[str] = []
    skipped: list[str] = []
    for out in run.docs:
        ident = out.doc
        raw = raws.get(ident)
        if raw is None or not raw.attempts:
            skipped.append(f"{ident}: no provider call recorded")
            continue
        last = raw.attempts[-1]
        outcome_value = provider_outcome(last)
        if outcome_value not in {o.value for o in RecordedOutcome}:
            skipped.append(f"{ident}: last call has outcome {outcome_value}, not recorded")
            continue
        outcome = RecordedOutcome(outcome_value)
        try:
            pages = _pages(batch_dir, run, ident)
        except (OSError, ValueError) as error:
            raise BuildError(f"{ident}: batch pages: {error}") from error
        text, body, usage, meta = _record_parts(last, host, model_id)
        failure = out.failure
        detail = (
            failure.detail if failure is not None and failure.kind.value == outcome.value else None
        )
        record = make_record(pages, outcome, text, body, usage, meta, detail)
        target = record_path(store_dir, record.key)
        if target.exists() and not replace:
            raise BuildError(f"{ident}: {target.name} exists (use --replace)")
        write_record(store_dir, record)
        written.append(f"{ident}: {target.name} ({outcome.value})")
    return written, skipped


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mda.replay_build", description=__doc__)
    parser.add_argument("batch_dir", help="the batch folder given to extract-batch")
    parser.add_argument("run_dir", help="the folder extract-batch wrote (--out)")
    parser.add_argument(
        "--store",
        default=str(REPO_ROOT / DEFAULT_REPLAY_DIR),
        help="the replay store folder (default: tests/replay of this repository)",
    )
    parser.add_argument("--replace", action="store_true", help="overwrite existing records")
    args = parser.parse_args(argv)
    try:
        written, skipped = build_records(
            Path(args.batch_dir), Path(args.run_dir), Path(args.store), replace=args.replace
        )
    except BuildError as error:
        print(f"replay_build: {error}", file=sys.stderr)
        return 1
    for line in written:
        print(f"written {line}")
    for line in skipped:
        print(f"skipped {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
