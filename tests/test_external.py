"""The external extractor and its Anthropic layer (plan 5.10, T-EXT 1 and 2).

Every call goes to a fake provider: an in-process transport or a server on the
loopback address (``tests/fake_anthropic.py``). No test reaches the network or
reads a real key.
"""

import io
import json
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
from mdcontract.enums import DocType, FailureKind
from PIL import Image
from pydantic import JsonValue

from mda.config import ConfigError, model_output_schema, parse_config, require_environment
from mda.extract import ExtractOptions, ExtractOutcome, Failure, Success
from mda.extract.attempts import (
    RAW_FORMAT,
    Attempt,
    decode_attempts,
    encode_attempts,
    without_secret,
)
from mda.extract.external import HINT_SENTENCES, HINT_SEPARATOR, ExternalExtractor, load_prompt
from mda.extract.images import PageImageError, SentImage, box_for, fit_page
from mda.extract.provider_anthropic import (
    CUSTOM_HEADERS_ENV,
    LOG_ENV,
    AnthropicLayer,
    CallResult,
    Report,
    RequestSettings,
    base_url_host,
    classify,
    flat_usage,
    response_text,
)
from tests.external_support import FAKE_KEY, MODEL, external_content, good_text, make_extractor
from tests.fake_anthropic import (
    FakeProvider,
    Reply,
    Script,
    error_body,
    message,
    mock_transport,
    success_reply,
    text_block,
    thinking_block,
)
from tests.samples import image_bytes, jpeg, png

MOCK_URL = "https://api.anthropic.com"
OPTS = ExtractOptions(doc_type_hint=None, max_long_edge=2296)
SCHEMA_FILE = (
    Path(__file__).resolve().parent.parent
    / "vendor"
    / "contract"
    / "schemas"
    / "model_output.schema.json"
)
# Header names the SDK sends on its own (besides its x-stainless-* ones). Anything
# else would come from outside the configuration: the environment, a beta, a trace.
SDK_HEADERS = frozenset(
    {
        "host",
        "accept",
        "accept-encoding",
        "connection",
        "content-type",
        "content-length",
        "user-agent",
        "authorization",
        "anthropic-version",
    }
)


def obj(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def arr(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def run_mock(script: Script, pages: list[bytes], opts: ExtractOptions = OPTS) -> ExtractOutcome:
    extractor = make_extractor(MOCK_URL, transport=mock_transport(script))
    return extractor.extract(pages, opts)


def attempts_of(outcome: ExtractOutcome) -> list[Attempt]:
    assert outcome.raw_response is not None
    found = decode_attempts(outcome.raw_response)
    assert found is not None
    return found


def extra_headers(headers: dict[str, str]) -> set[str]:
    return {h for h in headers if h not in SDK_HEADERS and not h.startswith("x-stainless-")}


# --- T-EXT 1: the request --------------------------------------------------------------


def test_t_ext_1_request_has_the_mark_no_tools_no_fallback_no_outside_text() -> None:
    """T-EXT 1: 외부 추출기의 요청(본문을 가로채 본다): 그림마다 "넘치면 오류"가 켜져 있고,
    도구가 없고, 다른 모델로 넘기는 설정이 없고, 문서 밖의 글(파일 이름, ID)이 없다.
    (The file names and IDs of a batch: tests/test_external_jobs.py.)"""
    pages = [png((300, 420), 1), png((300, 420), 2)]
    script = Script(success_reply(good_text(2)))
    outcome = run_mock(script, pages)
    assert isinstance(outcome, Success)
    (sent,) = script.requests
    body = sent.body
    assert sent.path == "/v1/messages"
    assert sent.headers["host"] == "api.anthropic.com"
    assert set(body) == {
        "model",
        "max_tokens",
        "system",
        "messages",
        "thinking",
        "output_config",
        "stream",
    }
    assert body["model"] == MODEL
    assert body["max_tokens"] == 16000
    assert body["stream"] is True
    assert body["thinking"] == {"type": "adaptive"}
    output_config = obj(body["output_config"])
    assert set(output_config) == {"effort", "format"}
    assert output_config["effort"] == "medium"
    schema_format = obj(output_config["format"])
    assert schema_format["type"] == "json_schema"
    # The contract's schema file, unchanged (key order included).
    file_schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert json.dumps(schema_format["schema"]) == json.dumps(file_schema)
    assert body["system"] == load_prompt("v1")
    (user,) = arr(body["messages"])
    user = obj(user)
    assert set(user) == {"role", "content"}
    assert user["role"] == "user"
    blocks = [obj(block) for block in arr(user["content"])]
    assert [block["type"] for block in blocks] == ["image", "image"]
    for block in blocks:
        assert set(block) == {"type", "source", "transformations"}
        assert block["transformations"] == {"oversized_image": "error"}
        assert obj(block["source"])["media_type"] == "image/png"
    assert sent.images() == pages
    assert "anthropic-beta" not in sent.headers
    assert extra_headers(sent.headers) == set()
    assert sent.headers["authorization"] == f"Bearer {FAKE_KEY}"


def ordered(text: str | bytes) -> object:
    """JSON with every object as its list of (key, value) pairs, in written order."""
    return json.loads(text, object_pairs_hook=list)


def test_the_sent_schema_is_the_contract_file_in_its_key_order() -> None:
    """The schema in the request's bytes equals the contract's schema file as JSON
    with the keys in the file's order (compared as ordered pairs, nothing sorted)."""
    script = Script(success_reply(good_text(1)))
    assert isinstance(run_mock(script, [png((300, 420), 29)]), Success)
    (sent,) = script.requests
    request = ordered(sent.raw)
    assert isinstance(request, list)
    config = dict(request)["output_config"]
    assert isinstance(config, list)
    schema_format = dict(config)["format"]
    assert isinstance(schema_format, list)
    sent_schema = dict(schema_format)["schema"]
    file_schema = ordered(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert sent_schema == file_schema
    # The comparison sees key order: the same schema with its top-level keys in
    # another order is equal as plain JSON and unequal here.
    plain = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    turned = dict(reversed(list(plain.items())))
    assert turned == plain
    assert ordered(json.dumps(turned)) != file_schema


@pytest.mark.parametrize("hint", [DocType.DELIVERY_NOTE, DocType.PURCHASE_ORDER])
def test_t_ext_1_a_chosen_kind_adds_only_its_fixed_sentence(hint: DocType) -> None:
    """T-EXT 1 with a re-read's chosen kind: the only text beyond the prompt is the
    fixed sentence of that kind from HINT_SENTENCES, after the prompt in system; the
    user message still holds the page images alone."""
    script = Script(success_reply(good_text(1)))
    page = png((300, 420), 30)
    opts = ExtractOptions(doc_type_hint=hint, max_long_edge=2296)
    assert isinstance(run_mock(script, [page], opts), Success)
    (sent,) = script.requests
    assert sent.body["system"] == load_prompt("v1") + HINT_SEPARATOR + HINT_SENTENCES[hint]
    (user,) = arr(sent.body["messages"])
    assert [obj(b)["type"] for b in arr(obj(user)["content"])] == ["image"]
    assert sent.images() == [page]


def test_without_a_hint_the_request_is_byte_for_byte_the_same() -> None:
    """The tuning ran without hints: a request without one is unchanged."""
    first, second = Script(success_reply(good_text(1))), Script(success_reply(good_text(1)))
    page = png((300, 420), 31)
    run_mock(first, [page])
    run_mock(second, [page], ExtractOptions(doc_type_hint=None, max_long_edge=2296))
    assert first.requests[0].raw == second.requests[0].raw
    assert first.requests[0].body["system"] == load_prompt("v1")
    for sentence in HINT_SENTENCES.values():
        assert sentence not in first.requests[0].raw.decode("utf-8")


def test_hint_sentences_are_fixed_text() -> None:
    """R10: exactly one sentence per kind, these strings."""
    assert HINT_SENTENCES == {
        DocType.DELIVERY_NOTE: (
            "A person who saw this document chose its kind, delivery_note (거래명세서),"
            " so set doc_type to delivery_note and read the document as one."
        ),
        DocType.PURCHASE_ORDER: (
            "A person who saw this document chose its kind, purchase_order (발주서),"
            " so set doc_type to purchase_order and read the document as one."
        ),
        DocType.OTHER: (
            "A person who saw this document chose its kind, other,"
            " so set doc_type to other and read the document as one."
        ),
    }
    for sentence in HINT_SENTENCES.values():
        assert sentence.count(".") == 1
        assert sentence.endswith(".")


def test_t_ext_1_jpeg_pages_go_with_their_media_type() -> None:
    script = Script(success_reply(good_text(1)))
    page = jpeg((300, 420), 3)
    assert isinstance(run_mock(script, [page]), Success)
    (sent,) = script.requests
    block = obj(arr(obj(arr(sent.body["messages"])[0])["content"])[0])
    assert obj(block["source"])["media_type"] == "image/jpeg"
    assert sent.images() == [page]


def test_hostile_environment_changes_nothing_in_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Variables the SDK or the HTTP client could read (another address, another
    credential, a profile, tracing with content, proxies) do not change where the
    request goes, its credential, its headers or its body."""
    hostile = {
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
        "ANTHROPIC_AUTH_TOKEN": "another-credential",
        "ANTHROPIC_PROFILE": "someone",
        "ANTHROPIC_CONFIG_DIR": "/nonexistent",
        "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE": "content",
        "ANTHROPIC_OPEN_TELEMETRY_PROPAGATION": "true",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "ALL_PROXY": "http://127.0.0.1:9",
        "http_proxy": "http://127.0.0.1:9",
        "https_proxy": "http://127.0.0.1:9",
    }
    for name, value in hostile.items():
        monkeypatch.setenv(name, value)
    script = Script(success_reply(good_text(1)))
    with FakeProvider(script) as provider:
        outcome = make_extractor(provider.base_url).extract([png((300, 420), 4)], OPTS)
    assert isinstance(outcome, Success), outcome
    (sent,) = script.requests
    assert sent.headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert extra_headers(sent.headers) == set()
    assert "another-credential" not in json.dumps(sent.headers)
    assert set(sent.body) == {
        "model",
        "max_tokens",
        "system",
        "messages",
        "thinking",
        "output_config",
        "stream",
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [(CUSTOM_HEADERS_ENV, "anthropic-beta: something"), (LOG_ENV, "debug"), (LOG_ENV, "")],
)
def test_sdk_variables_that_change_requests_or_print_them_refuse_the_extractor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, value: str
) -> None:
    """ANTHROPIC_CUSTOM_HEADERS adds headers to every request; ANTHROPIC_LOG has the
    SDK and HTTP client print requests and response headers to standard error.
    Either one set, whatever its value, and the external extractor does not start."""
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        AnthropicLayer(FAKE_KEY, MOCK_URL, RequestSettings(MODEL, 16000, "medium"))
    config = parse_config(external_content(MOCK_URL))
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_bytes(b"")
    env = {"ANTHROPIC_API_KEY": FAKE_KEY, "MDA_COST_LEDGER": str(ledger), name: value}
    with pytest.raises(ConfigError, match=name) as caught:
        require_environment(config, env)
    assert FAKE_KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://api.anthropic.com", "api.anthropic.com"),
        ("https://api.anthropic.com/", "api.anthropic.com"),
        ("https://example.test:8443", "example.test:8443"),
        ("http://127.0.0.1:5000", "127.0.0.1:5000"),
        ("http://localhost:5000", "localhost:5000"),
    ],
)
def test_accepted_addresses(url: str, host: str) -> None:
    assert base_url_host(url) == host


@pytest.mark.parametrize(
    "url",
    [
        "http://api.anthropic.com",
        "https://user@api.anthropic.com",
        "https://api.anthropic.com/v2",
        "https://api.anthropic.com?x=1",
        "ftp://api.anthropic.com",
        "api.anthropic.com",
        "",
    ],
)
def test_refused_addresses(url: str) -> None:
    with pytest.raises(ValueError, match="base_url"):
        base_url_host(url)


# --- T-EXT 2: the response ---------------------------------------------------------------


def test_t_ext_2_json_found_after_a_thinking_block() -> None:
    """T-EXT 2: 응답에서 생각 블록이 앞서도 JSON을 찾는다."""
    body = message([thinking_block("about the table"), text_block(good_text(1))])
    outcome = run_mock(Script(Reply("stream", body)), [png((300, 420), 5)])
    assert isinstance(outcome, Success), outcome
    assert outcome.result.header.doc_number.value == "FAKE-ext"
    assert [a.outcome for a in attempts_of(outcome)] == ["success"]


@pytest.mark.parametrize(
    ("stop_reason", "kind"),
    [
        ("refusal", FailureKind.REFUSAL),
        ("max_tokens", FailureKind.TRUNCATED),
        ("model_context_window_exceeded", FailureKind.TRUNCATED),
    ],
)
def test_t_ext_2_refusal_and_output_limit_fail_before_the_shape_is_read(
    stop_reason: str, kind: FailureKind
) -> None:
    """T-EXT 2: 거절과 출력 상한은 꼴을 읽기 전에 실패가 된다. The text here is valid
    JSON in the contract's shape, so only the stop reason can make it fail."""
    refused = stop_reason == "refusal"
    details: JsonValue = {"type": "refusal", "category": "cyber"} if refused else None
    body = message(
        [text_block(good_text(1))],
        stop_reason=stop_reason,
        stop_details=details,
        output_tokens=300,
    )
    outcome = run_mock(Script(Reply("stream", body)), [png((300, 420), 6)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is kind
    assert stop_reason in outcome.detail
    assert outcome.usage is not None
    assert outcome.usage["output_tokens"] == 300
    (attempt,) = attempts_of(outcome)
    assert attempt.outcome == kind.value
    assert obj(attempt.body)["stop_reason"] == stop_reason


@pytest.mark.parametrize("stop_reason", ["tool_use", "pause_turn", "stop_sequence", None])
def test_other_stop_reasons_are_malformed(stop_reason: str | None) -> None:
    verdict = classify(message([text_block(good_text(1))], stop_reason=str(stop_reason)))
    assert verdict.outcome == "malformed"
    raw = message([text_block(good_text(1))])
    raw["stop_reason"] = stop_reason
    assert classify(raw).outcome == ("success" if stop_reason == "end_turn" else "malformed")


def test_classify_reads_text_by_block_type() -> None:
    assert classify(message([thinking_block("x")])).outcome == "malformed"
    assert classify({"type": "error"}).outcome == "malformed"
    assert classify("text").outcome == "malformed"
    body = message([thinking_block("x"), text_block('{"a"'), text_block(": 1}")])
    verdict = classify(body)
    assert (verdict.outcome, verdict.text) == ("success", '{"a": 1}')
    assert response_text(body) == '{"a": 1}'


def test_malformed_text_goes_through_the_shared_checks() -> None:
    outcome = run_mock(Script(success_reply('{"schema_version": ')), [png((300, 420), 7)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.MALFORMED
    assert outcome.detail.startswith("not JSON")
    # The provider layer took the response; the shared checks refused it.
    assert [a.outcome for a in attempts_of(outcome)] == ["success"]


def test_flat_usage_keeps_whole_counts_only() -> None:
    usage = obj(message([], input_tokens=10, output_tokens=20, thinking_tokens=5)["usage"])
    assert flat_usage(usage) == {
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "thinking_tokens": 5,
    }
    assert flat_usage({"input_tokens": True, "output_tokens": -1, "x": 3}) == {}
    assert flat_usage(None) == {}


# --- errors, retries and time limits ---------------------------------------------------


def test_http_error_is_a_provider_error_and_is_not_retried() -> None:
    body = error_body("invalid_request_error", "image dimensions exceed the maximum")
    script = Script(Reply("error", body, status=400, request_id="req_bad"))
    outcome = run_mock(script, [png((300, 420), 8)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert "HTTP 400 invalid_request_error" in outcome.detail
    assert len(script.requests) == 1
    assert outcome.provider_meta is not None
    assert outcome.provider_meta.request_id == "req_bad"
    (attempt,) = attempts_of(outcome)
    assert attempt.outcome == "provider_error"
    assert attempt.body == body


@pytest.mark.parametrize("status", [429, 500, 529])
def test_server_errors_are_not_retried(status: int) -> None:
    script = Script(Reply("error", error_body("overloaded_error", "busy"), status=status))
    outcome = run_mock(script, [png((300, 420), 9)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert len(script.requests) == 1


def test_a_transport_error_is_tried_once_more() -> None:
    script = Script(success_reply(good_text(1)), queue=[Reply("close")])
    outcome = run_mock(script, [png((300, 420), 10)])
    assert isinstance(outcome, Success), outcome
    assert len(script.requests) == 2
    assert [a.outcome for a in attempts_of(outcome)] == ["provider_error", "success"]


def test_two_transport_errors_fail() -> None:
    script = Script(Reply("close"))
    outcome = run_mock(script, [png((300, 420), 11)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert outcome.detail.endswith("(2 calls)")
    assert len(script.requests) == 2


# The limits below are the plan's 180 s and 400 s made 1 s and 1.5 s; a call
# must end within its limit plus SLACK.
LIMIT = 1.0
SLACK = 0.5


def run_timed(script: Script, total: float, shade: int) -> tuple[ExtractOutcome, float]:
    with FakeProvider(script) as provider:
        start = time.monotonic()
        outcome = make_extractor(provider.base_url, call_limit=LIMIT, total_limit=total).extract(
            [png((300, 420), shade)], OPTS
        )
        return outcome, time.monotonic() - start


def assert_cut(outcome: ExtractOutcome, calls: int, input_tokens: int | None) -> None:
    """A deadline ended every call: timeout, each call's output counted as
    max_tokens, its input as reported."""
    assert isinstance(outcome, Failure), outcome
    assert outcome.kind is FailureKind.TIMEOUT
    assert outcome.usage is not None
    assert outcome.usage["cut_calls"] == calls
    assert outcome.usage["output_tokens"] == 16000 * calls
    assert outcome.usage.get("input_tokens") == input_tokens
    assert [a.outcome for a in attempts_of(outcome)] == ["timeout"] * calls


def test_no_answer_within_the_call_limit_is_a_timeout_tried_once_more() -> None:
    """No response headers: the HTTP timeout (the call's limit) ends each call."""
    outcome, elapsed = run_timed(Script(Reply("sleep", stall=10.0)), total=10, shade=12)
    assert_cut(outcome, calls=2, input_tokens=None)
    assert 2 * LIMIT <= elapsed < 2 * LIMIT + SLACK
    assert [a.body for a in attempts_of(outcome)] == [None, None]


def test_pings_alone_do_not_keep_a_call_alive() -> None:
    """Only ping events after message_start: the SDK yields no event, the wall
    clock still ends the call at its limit."""
    body = message([text_block(good_text(1))], input_tokens=321)
    reply = Reply("stream", body, events_before_stall=1, pings=0.1, stall=10.0)
    outcome, elapsed = run_timed(Script(reply), total=LIMIT, shade=20)
    assert_cut(outcome, calls=1, input_tokens=321)
    assert elapsed < LIMIT + SLACK


def test_a_few_bytes_at_a_time_do_not_keep_a_call_alive() -> None:
    """The next event arrives one byte every 0.05 s: no read timeout fires and no
    event completes, the wall clock ends the call at its limit."""
    body = message([text_block(good_text(1))], input_tokens=322)
    reply = Reply("stream", body, events_before_stall=1, trickle=0.05, stall=10.0)
    outcome, elapsed = run_timed(Script(reply), total=LIMIT, shade=21)
    assert_cut(outcome, calls=1, input_tokens=322)
    assert elapsed < LIMIT + SLACK


def test_slow_events_are_cut_at_the_call_limit() -> None:
    """Every event arrives well within the read timeout, but the whole answer would
    take 3.6 s (six events 0.6 s apart)."""
    body = message([text_block(good_text(1))])
    outcome, elapsed = run_timed(Script(Reply("stream", body, gap=0.6)), total=LIMIT, shade=13)
    assert_cut(outcome, calls=1, input_tokens=7797)
    assert elapsed < LIMIT + SLACK


def test_silence_in_the_middle_of_a_response_is_cut() -> None:
    """Three events 0.4 s apart, then silence: the read timeout alone (the limit
    after the last byte at 0.8 s) would end the call at 1.8 s; the wall clock ends
    it at 1 s."""
    body = message([text_block(good_text(1))])
    reply = Reply("stream", body, events_before_stall=3, gap=0.4, stall=10.0)
    outcome, elapsed = run_timed(Script(reply), total=LIMIT, shade=14)
    assert_cut(outcome, calls=1, input_tokens=7797)
    assert elapsed < LIMIT + SLACK
    (attempt,) = attempts_of(outcome)
    assert obj(attempt.body)["type"] == "message"  # what had arrived


def test_the_total_limit_bounds_the_second_call() -> None:
    reply = Reply("stream", message([text_block(good_text(1))]), events_before_stall=1, stall=10.0)
    outcome, elapsed = run_timed(Script(reply), total=1.5, shade=22)
    assert_cut(outcome, calls=2, input_tokens=2 * 7797)
    assert elapsed < 1.5 + SLACK


def test_success_after_a_timeout_sums_the_usage_of_both_calls() -> None:
    first = Reply(
        "stream",
        message([text_block(good_text(1))], input_tokens=100, output_tokens=7),
        events_before_stall=2,
        stall=10.0,
    )
    second = success_reply(good_text(1), input_tokens=1000, output_tokens=50)
    outcome, _elapsed = run_timed(Script(second, queue=[first]), total=10, shade=15)
    assert isinstance(outcome, Success), outcome
    assert outcome.usage is not None
    # The first call's message_start reported 100 input tokens; its output is
    # counted as max_tokens because the deadline cut it.
    assert outcome.usage["input_tokens"] == 1100
    assert outcome.usage["output_tokens"] == 16000 + 50
    assert outcome.usage["cut_calls"] == 1
    assert [a.outcome for a in attempts_of(outcome)] == ["timeout", "success"]


def test_a_stream_without_message_stop_is_not_a_response() -> None:
    """The stream ends after message_delta (stop reason end_turn, a complete JSON
    text) but before message_stop: not a success. It is a provider_error tried once
    more, like a broken connection, with the tokens seen."""
    body = message([text_block(good_text(1))], input_tokens=400, output_tokens=60)
    script = Script(Reply("stream", body, events_before_stall=5))
    outcome = run_mock(script, [png((300, 420), 23)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert "ended before message_stop" in outcome.detail
    assert len(script.requests) == 2
    assert outcome.usage is not None
    assert outcome.usage["input_tokens"] == 800
    assert outcome.usage["output_tokens"] == 120
    assert [a.outcome for a in attempts_of(outcome)] == ["provider_error", "provider_error"]


def test_a_body_that_is_not_plain_json_keeps_the_tokens() -> None:
    reply = Reply(
        "stream",
        message([text_block(good_text(1))], input_tokens=900),
        events_before_stall=1,
        error_data='{"type": "error", "error": {"type": "api_error", "message": "x"}, "n": 1e400}',
    )
    outcome = run_mock(Script(reply), [png((300, 420), 24)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert "could not be kept" in outcome.detail
    assert outcome.raw_response is None
    assert outcome.usage is not None
    assert outcome.usage["input_tokens"] == 900


def test_a_cookie_a_response_sets_never_goes_back() -> None:
    """Neither the retry of the same document nor the next document's request
    carries a cookie the provider set."""
    cookie = (("set-cookie", "session=fromprovider; Path=/"),)
    broken = Reply(
        "stream",
        message([text_block(good_text(1))]),
        events_before_stall=2,
        headers=cookie,
    )
    ok = Reply("stream", message([text_block(good_text(1))]), headers=cookie)
    script = Script(ok, queue=[broken])
    with FakeProvider(script) as provider:
        extractor = make_extractor(provider.base_url)
        assert isinstance(extractor.extract([png((300, 420), 25)], OPTS), Success)
        assert isinstance(extractor.extract([png((300, 420), 26)], OPTS), Success)
    assert len(script.requests) == 3
    for sent in script.requests:
        assert "cookie" not in sent.headers
    mocked = Script(ok)
    extractor = make_extractor(MOCK_URL, transport=mock_transport(mocked))
    for shade in (27, 28):
        assert isinstance(extractor.extract([png((300, 420), shade)], OPTS), Success)
    assert [("cookie" in r.headers) for r in mocked.requests] == [False, False]


# --- images ----------------------------------------------------------------------------


def test_box_keeps_the_pack_shape() -> None:
    assert box_for(2296, 1624, 2296) == (1624, 2296)
    assert box_for(2296, 2296, 1624) == (2296, 1624)
    assert box_for(1624, 1624, 2296) == (1148, 1624)
    assert box_for(1624, 2296, 1624) == (1624, 1148)


def test_a_page_that_fits_is_sent_as_received() -> None:
    page = png((1624, 2296), 1)
    sent = fit_page(page, 2296)
    assert sent.data == page
    assert (sent.width, sent.height, sent.scaled) == (1624, 2296, False)


@pytest.mark.parametrize(
    ("size", "edge", "expected_size"),
    [
        ((1624, 2296), 1624, (1148, 1623)),
        ((2296, 1624), 1624, (1623, 1148)),
        ((1624, 2296), 1148, (812, 1148)),
    ],
)
def test_a_larger_page_is_scaled_into_the_box(
    size: tuple[int, int], edge: int, expected_size: tuple[int, int]
) -> None:
    page = png(size, 2)
    sent = fit_page(page, edge)
    assert sent.scaled
    assert sent.media_type == "image/png"
    with Image.open(io.BytesIO(sent.data)) as image:
        assert image.format == "PNG"
        assert image.size == expected_size == (sent.width, sent.height)
    # The same input gives the same bytes (one fixed filter and encoder).
    assert fit_page(page, edge).data == sent.data


def test_a_scaled_jpeg_stays_a_jpeg() -> None:
    sent = fit_page(jpeg((1624, 2296), 3), 1624)
    assert sent.media_type == "image/jpeg"
    with Image.open(io.BytesIO(sent.data)) as image:
        assert image.format == "JPEG"
        assert image.size == (1148, 1623)


@pytest.mark.parametrize("mode", ["L", "RGBA", "P"])
def test_modes_scale(mode: str) -> None:
    sent = fit_page(image_bytes((1624, 2296), "PNG", 4, mode), 1624)
    assert (sent.width, sent.height) == (1148, 1623)


def test_a_page_that_is_not_an_image_is_not_sent() -> None:
    with pytest.raises(PageImageError):
        fit_page(b"GIF89a....", 2296)
    script = Script(success_reply(good_text(1)))
    outcome = run_mock(script, [b"not an image"])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert script.requests == []


def test_the_request_carries_scaled_pages_when_the_knob_says_so() -> None:
    page = png((1624, 2296), 5)
    script = Script(success_reply(good_text(1)))
    outcome = run_mock(script, [page], ExtractOptions(doc_type_hint=None, max_long_edge=1624))
    assert isinstance(outcome, Success)
    (image,) = script.requests[0].images()
    assert image != page
    with Image.open(io.BytesIO(image)) as opened:
        assert opened.size == (1148, 1623)


# --- raw responses -----------------------------------------------------------------------


def test_raw_attempts_round_trip_and_refuse_other_shapes() -> None:
    attempts = [Attempt("timeout", None), Attempt("success", {"type": "message", "k": "값"})]
    raw = encode_attempts(attempts)
    assert decode_attempts(raw) == attempts
    assert json.loads(raw)["format"] == RAW_FORMAT
    assert decode_attempts(b'{"fake": "refusal"}') is None
    assert decode_attempts(b"not json") is None
    assert decode_attempts(json.dumps({"format": RAW_FORMAT, "attempts": [{}]}).encode()) is None
    bad = {"format": RAW_FORMAT, "attempts": [{"outcome": "interrupted", "body": None}]}
    assert decode_attempts(json.dumps(bad).encode()) is None
    with pytest.raises(ValueError, match="outcome"):
        encode_attempts([Attempt("interrupted", None)])


def test_lone_surrogates_do_not_break_the_raw_response() -> None:
    raw = encode_attempts([Attempt("success", {"text": "a\ud800b"})])
    decoded = decode_attempts(raw)
    assert decoded == [Attempt("success", {"text": "a�b"})]


def test_the_key_never_reaches_a_returned_text_or_body() -> None:
    """A provider that echoes the key back (in an error message, a header-like body
    field or a request id) still leaves no key in the outcome."""
    body = error_body("authentication_error", f"bad key {FAKE_KEY}", request_id=FAKE_KEY)
    body[FAKE_KEY] = [FAKE_KEY]
    script = Script(Reply("error", body, status=401, request_id=FAKE_KEY))
    outcome = run_mock(script, [png((300, 420), 16)])
    assert isinstance(outcome, Failure)
    assert FAKE_KEY not in outcome.detail
    assert outcome.raw_response is not None
    assert FAKE_KEY.encode() not in outcome.raw_response
    assert outcome.provider_meta is not None
    assert FAKE_KEY not in repr(outcome.provider_meta)


# --- round 3: retries, sending, connections, finished responses -------------------------


class FailingSecond:
    """A provider layer whose first call is cut by its deadline (100 input tokens
    reported, output counted as 16,000) and whose second call raises, after
    reporting 200 input tokens or before reporting anything."""

    host = "api.anthropic.com"
    settings = RequestSettings(MODEL, 16000, "medium")

    def __init__(self, report_first: bool) -> None:
        self.report_first = report_first
        self.calls = 0

    def call(
        self,
        images: Sequence[SentImage],
        system_text: str,
        schema: dict[str, object],
        limit_seconds: float,
        report: Report | None = None,
    ) -> CallResult:
        self.calls += 1
        if self.calls == 1:
            usage = {"input_tokens": 100, "output_tokens": 16000, "cut_calls": 1}
            return CallResult("timeout", "timeout", "", None, usage, None, None, True)
        if self.report_first:
            assert report is not None
            report({"input_tokens": 200})
        raise RuntimeError("the layer broke")


@pytest.mark.parametrize(("report_first", "second_input"), [(True, 200), (False, 0)])
def test_an_exception_in_a_retry_counts_each_call_once(
    report_first: bool, second_input: int
) -> None:
    """R4: the second call raises after or before reporting its tokens. The
    outcome's usage is the first call's plus what the second reported: the first
    call is not counted twice."""
    layer = FailingSecond(report_first)
    extractor = ExternalExtractor(layer, load_prompt("v1"), model_output_schema())
    outcome = extractor.extract([png((300, 420), 40)], OPTS)
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.PROVIDER_ERROR
    assert outcome.usage is not None
    assert outcome.usage["input_tokens"] == 100 + second_input
    assert outcome.usage["output_tokens"] == 16000
    assert outcome.usage["cut_calls"] == 1
    assert extractor.spent == {}  # emptied when extract returned (F4)


@pytest.mark.parametrize(
    ("timeout", "counted"),
    [
        ("PoolTimeout", False),
        ("ConnectTimeout", False),
        ("WriteTimeout", False),
        ("ReadTimeout", True),
    ],
)
def test_a_timeout_before_the_request_went_out_counts_no_output(
    timeout: str, counted: bool
) -> None:
    """R5: waiting for a connection, connecting or writing the request timed out
    (twice): the provider cannot have produced anything, so no output is counted.
    A read timeout comes after the request went out: max_tokens each."""
    script = Script(Reply("raise", timeout=timeout))
    outcome = run_mock(script, [png((300, 420), 41)])
    assert isinstance(outcome, Failure)
    assert outcome.kind is FailureKind.TIMEOUT
    assert len(script.requests) == 2
    usage = outcome.usage or {}
    if counted:
        assert usage["output_tokens"] == 2 * 16000
        assert usage["cut_calls"] == 2
    else:
        assert usage.get("output_tokens", 0) == 0
        assert "cut_calls" not in usage


def test_every_call_has_its_own_connection() -> None:
    """R7: against a server that keeps connections open (HTTP/1.1), three documents
    read one after another each arrive on a new connection (a new client port): no
    connection a late watchdog might still close is used again."""
    ok = Reply("stream", message([text_block(good_text(1))]))
    script = Script(ok)
    with FakeProvider(script, keep_alive=True) as provider:
        extractor = make_extractor(provider.base_url)
        for shade in (42, 43, 44):
            assert isinstance(extractor.extract([png((300, 420), shade)], OPTS), Success)
    peers = [r.peer for r in script.requests]
    assert len(peers) == 3
    assert len(set(peers)) == 3


def slow_after_the_stream(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Make the layer's work on a response that has already arrived slow (it
    removes the key from every body it returns), past the call's deadline."""

    def slow(value: JsonValue, secret: str) -> JsonValue:
        time.sleep(seconds)
        return without_secret(value, secret)

    monkeypatch.setattr("mda.extract.provider_anthropic.without_secret", slow)


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        (
            Reply("stream", message([text_block("{}")], stop_reason="refusal")),
            FailureKind.REFUSAL,
        ),
        (
            Reply("stream", message([text_block("{")], stop_reason="max_tokens")),
            FailureKind.TRUNCATED,
        ),
        (
            Reply("error", error_body("invalid_request_error", "too big"), status=400),
            FailureKind.PROVIDER_ERROR,
        ),
    ],
)
def test_a_response_that_arrived_before_the_deadline_keeps_its_kind(
    monkeypatch: pytest.MonkeyPatch, reply: Reply, kind: FailureKind
) -> None:
    """R9: the whole response arrived before the 1 s deadline; reading it took
    past the deadline. It stays a refusal, a truncated answer or an HTTP error,
    and it is not tried again."""
    script = Script(reply)
    extractor = make_extractor(
        MOCK_URL, transport=mock_transport(script), call_limit=LIMIT, total_limit=10
    )
    slow_after_the_stream(monkeypatch, 0.6)
    outcome = extractor.extract([png((300, 420), 45)], OPTS)
    assert isinstance(outcome, Failure)
    assert outcome.kind is kind
    assert len(script.requests) == 1
    assert outcome.usage is None or "cut_calls" not in outcome.usage
