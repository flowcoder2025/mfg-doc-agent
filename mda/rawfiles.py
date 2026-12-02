"""``raw-<doc_id>.json`` of a run folder (contract ``RawResponses``, plan 2 decision 3).

Built from a document's newest job and its raw response file, for
``mda extract-batch`` now and ``mda run-case`` later:

* the external extractor's raw response lists its calls
  (``mda.extract.attempts``): those become the attempts, except that a last call
  the provider layer took (``success``) becomes ``malformed`` when the shared
  checks then refused its text, as ``RawAttempt`` asks. A job that failed after
  that for its own reasons (the cost or the result could not be recorded:
  ``provider_error``, ``interrupted``) keeps ``success`` for the call, whose answer
  was complete; ``doc-<doc_id>.json`` gives the job's failure;
* the raw response of another extractor (fake, replay) is one attempt whose
  outcome is the job's (``success`` or its failure kind) and whose body is the
  raw response read as JSON, or as text when it is not JSON;
* a job without a raw response file (no call was made: a cost cap, a missing
  page, or a failure the extractor reported without a response) has no attempts.

The file holds response bodies only: no request, header or key. Every lone
surrogate in its text is replaced by U+FFFD so the file is UTF-8.
"""

import json
from pathlib import Path

from mdcontract.enums import FailureKind
from mdcontract.run import RawAttempt, RawResponses
from pydantic import JsonValue

from mda.extract.attempts import decode_attempts, without_surrogates
from mda.models import Job, JobStatus


def _body(raw: bytes) -> JsonValue:
    text = raw.decode("utf-8", errors="replace")
    try:
        value: JsonValue = json.loads(text)
    except (ValueError, RecursionError):
        return without_surrogates(text)
    return without_surrogates(value)


def _job_outcome(job: Job) -> FailureKind | None:
    """``None`` for a succeeded job, else its failure kind."""
    if job.status == JobStatus.SUCCEEDED.value:
        return None
    if job.failure_kind is None:
        raise ValueError(f"job {job.pk} is {job.status} without a failure kind")
    return FailureKind(job.failure_kind)


def raw_responses(ident: str, job: Job, data_dir: Path) -> RawResponses:
    """The ``RawResponses`` of the document ``ident`` read by ``job`` (its newest)."""
    if job.raw_response_path is None:
        return RawResponses(doc=ident, attempts=[])
    raw = (data_dir / job.raw_response_path).read_bytes()
    listed = decode_attempts(raw)
    kind = _job_outcome(job)
    if listed is not None:
        outcomes = [item.outcome for item in listed]
        if kind is FailureKind.MALFORMED and outcomes and outcomes[-1] == "success":
            # The provider layer took the last answer and the shared checks refused
            # its text: that call's answer was malformed.
            outcomes[-1] = kind.value
        attempts = [
            RawAttempt.model_validate({"outcome": outcome, "body": item.body})
            for outcome, item in zip(outcomes, listed, strict=True)
        ]
        return RawResponses(doc=ident, attempts=attempts)
    outcome = "success" if kind is None else kind.value
    attempt = RawAttempt.model_validate({"outcome": outcome, "body": _body(raw)})
    return RawResponses(doc=ident, attempts=[attempt])


def raw_text(raws: RawResponses) -> str:
    """The file's text: indented JSON with a final newline."""
    return raws.model_dump_json(indent=2) + "\n"
