"""The local extractor without a model (docs/local.md): attempts and their inputs
(T-LOCAL 1), the time limit, the raw response, the problem list and the schema's order."""

import json
from collections.abc import Sequence

import pytest
from mdcontract.enums import DocType, FailureKind
from mdcontract.extraction import (
    HEADER_FIELDS,
    LINE_FIELDS,
    ModelExtraction,
    ModelField,
    ModelHeader,
    ModelLine,
)
from pydantic import BaseModel, JsonValue

from mda.config import model_output_schema
from mda.extract import ExtractOptions, ExtractOutcome, Failure, Success
from mda.extract.attempts import Attempt, decode_attempts
from mda.extract.external import hint_sentence, load_prompt
from mda.extract.local import (
    PROBLEM_TEXT_LIMIT,
    Problem,
    Role,
    StopReason,
    answer_problems,
    load_local_texts,
    ordered_schema,
    problem_text,
)
from tests.local_support import (
    BROKEN_PLACES,
    INPUT_TOKENS,
    MODEL,
    OUTPUT_TOKENS,
    Answer,
    FakeRunner,
    broken,
    good,
    make_local,
)
from tests.samples import png

OPTS = ExtractOptions(doc_type_hint=None, max_long_edge=2296)
PAGE = png((300, 420), 1)


def attempts_of(outcome: ExtractOutcome) -> list[Attempt]:
    if outcome.raw_response is None:
        return []
    found = decode_attempts(outcome.raw_response)
    assert found is not None
    return found


def body(attempt: Attempt) -> dict[str, JsonValue]:
    assert isinstance(attempt.body, dict)
    return attempt.body


def failure(outcome: ExtractOutcome, kind: FailureKind) -> Failure:
    assert isinstance(outcome, Failure), outcome
    assert outcome.kind is kind, outcome.detail
    return outcome


# --- T-LOCAL 1: asking again -------------------------------------------------------------


def test_t_local_1_two_broken_answers_then_a_good_one_succeed() -> None:
    runner = FakeRunner([Answer(broken("a")), Answer(broken("b")), Answer(good())])
    outcome = make_local(runner).extract([PAGE], OPTS)
    assert isinstance(outcome, Success)
    assert outcome.result.lines[0].line_id == "p1-1"
    assert [a.outcome for a in attempts_of(outcome)] == ["malformed", "malformed", "success"]
    assert [body(a)["text"] for a in attempts_of(outcome)] == [broken("a"), broken("b"), good()]
    assert outcome.usage == {
        "input_tokens": 3 * INPUT_TOKENS,
        "output_tokens": 3 * OUTPUT_TOKENS,
    }
    assert outcome.provider_meta is not None
    meta = outcome.provider_meta
    assert (meta.provider_host, meta.model_id, meta.request_id) == ("local", MODEL, None)


def test_t_local_1_three_broken_answers_are_malformed() -> None:
    runner = FakeRunner([Answer(broken()), Answer("{"), Answer(broken()), Answer(good())])
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.MALFORMED)
    assert len(runner.calls) == 3
    assert [a.outcome for a in attempts_of(outcome)] == ["malformed"] * 3
    assert outcome.detail.startswith("semantic check: ")
    assert outcome.detail.endswith("(3 attempts)")
    assert outcome.usage is not None


def test_t_local_1_a_good_first_answer_is_one_call() -> None:
    runner = FakeRunner([Answer(good())])
    outcome = make_local(runner).extract([PAGE], OPTS)
    assert isinstance(outcome, Success)
    assert [a.outcome for a in attempts_of(outcome)] == ["success"]
    assert len(runner.calls) == 1


def three_inputs(texts: Sequence[str], hint: DocType | None = None) -> FakeRunner:
    runner = FakeRunner([Answer(text) for text in texts])
    make_local(runner).extract([PAGE], ExtractOptions(hint, 2296))
    assert len(runner.calls) == 3
    return runner


def test_the_three_inputs_differ_even_when_the_answer_does_not() -> None:
    # Generation is deterministic: the same input would give the same answer again.
    first, second, third = three_inputs([broken(), broken(), broken()]).calls
    assert first != second
    assert second != third
    assert first != third
    assert [t.role for t in first] == [Role.USER]
    assert [t.role for t in second] == [Role.USER, Role.ASSISTANT, Role.USER]
    assert [t.role for t in third] == [Role.USER]
    assert second[0] == first[0]
    assert second[1].text == broken()
    assert third[0].text.startswith(first[0].text.rstrip("\n"))
    # The third input is the first one and the problems, never an earlier answer.
    assert broken() not in third[0].text
    assert 'evidence_text": null' not in third[0].text.removeprefix(first[0].text.rstrip("\n"))


def test_every_problem_reaches_the_second_and_the_third_input() -> None:
    refused = make_local(FakeRunner([Answer(broken())] * 3)).extract([PAGE], OPTS)
    assert "and 4 more" in failure(refused, FailureKind.MALFORMED).detail  # finish shows five
    _first, second, third = three_inputs([broken(), broken(), broken()]).calls
    for place in BROKEN_PLACES:
        assert place in second[-1].text
        assert place in third[0].text
    assert "more" not in second[-1].text.split("\n- ", 1)[1].split("\n\n")[0]


def test_the_third_input_lists_the_problems_of_both_earlier_answers() -> None:
    data = json.loads(good())
    data["header"]["due_date"] = {
        "status": "absent",
        "value": "2026-01-02",
        "evidence_text": None,
        "page": None,
    }
    other = json.dumps(data)
    _first, second, third = three_inputs([broken(), other, good()]).calls
    assert "header.due_date" not in second[-1].text
    for place in ("header.due_date", *BROKEN_PLACES):
        assert place in third[0].text


@pytest.mark.parametrize("hint", [None, DocType.PURCHASE_ORDER, DocType.DELIVERY_NOTE])
def test_the_first_turn_is_the_prompt_the_chosen_kind_and_the_schema(hint: DocType | None) -> None:
    runner = three_inputs([broken()] * 3, hint)
    text = runner.calls[0][0].text
    assert text.startswith(load_prompt("v2").rstrip("\n"))
    sentences = [k for k in DocType if hint_sentence(k) in text]
    assert sentences == ([] if hint is None else [hint])
    shown = json.loads(text.split("JSON Schema:\n\n", 1)[1])
    assert shown == model_output_schema()
    # In the text itself, status comes before the value it decides, and the line's fields
    # and the document's keys are in the contract's order.
    names = list(ModelField.model_fields)
    at = [text.index(f'"{name}": {{', text.index('"ModelField"')) for name in names]
    assert at == sorted(at)
    order = json.loads(text.split("JSON Schema:\n\n", 1)[1])
    assert list(order["$defs"]["ModelLine"]["properties"]) == list(ModelLine.model_fields)
    assert list(order["properties"]) == list(ModelExtraction.model_fields)
    assert "{{" not in "".join(turn.text for call in runner.calls for turn in call)
    # The kind is in the retries too.
    if hint is not None:
        assert all(hint_sentence(hint) in call[0].text for call in runner.calls)


def test_pages_go_through_the_image_size_knob() -> None:
    runner = FakeRunner([Answer(good(2))])
    opts = ExtractOptions(None, 210)
    outcome = make_local(runner).extract([PAGE, png((100, 140), 2)], opts)
    assert isinstance(outcome, Success)
    assert [(i.scaled, max(i.width, i.height)) for i in runner.images[0]] == [
        (True, 207),  # the 148 x 210 box, by its short edge
        (False, 140),
    ]


def test_a_page_that_does_not_open_calls_and_loads_nothing() -> None:
    runner = FakeRunner([Answer(good())])
    outcome = failure(make_local(runner).extract([b"no image"], OPTS), FailureKind.PROVIDER_ERROR)
    assert outcome.detail.startswith("page image not sent: ")
    assert outcome.raw_response is None
    assert (runner.loads, runner.calls) == (0, [])


# --- the time limit ----------------------------------------------------------------------


def test_loading_counts_against_the_limit() -> None:
    # 890 s of loading and 20 s of generation are over 900 s together, not alone.
    runner = FakeRunner([Answer(good(), seconds=20.0)], load_seconds=890.0)
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TIMEOUT)
    assert [a.outcome for a in attempts_of(outcome)] == ["timeout"]
    assert runner.deadlines == [1900.0]  # the start (1000) and 900 s


def test_loading_alone_over_the_limit_makes_no_call() -> None:
    runner = FakeRunner([Answer(good()), Answer(good())], load_seconds=901.0)
    extractor = make_local(runner)
    outcome = failure(extractor.extract([PAGE], OPTS), FailureKind.TIMEOUT)
    assert runner.calls == []
    assert attempts_of(outcome) == []
    assert outcome.usage is None
    # The next document does not load again and has the whole limit.
    assert isinstance(extractor.extract([PAGE], OPTS), Success)
    assert runner.loads == 1


def test_only_the_document_that_loads_the_model_records_the_loading() -> None:
    runner = FakeRunner([Answer(broken()), Answer(good()), Answer(good())], load_seconds=30.0)
    extractor = make_local(runner)
    first = attempts_of(extractor.extract([PAGE], OPTS))
    second = attempts_of(extractor.extract([PAGE], OPTS))
    assert runner.loads == 1
    assert [body(a).get("load_seconds") for a in first] == [30.0, None]
    assert [body(a).get("load_seconds") for a in second] == [None]


def test_a_complete_answer_after_the_limit_is_a_timeout() -> None:
    runner = FakeRunner([Answer(good(), seconds=901.0)], load_seconds=0.0)
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TIMEOUT)
    (only,) = attempts_of(outcome)
    assert only.outcome == "timeout"
    assert body(only)["finish_reason"] == "stop"
    # On the limit is not after it.
    exact = FakeRunner([Answer(good(), seconds=900.0)], load_seconds=0.0)
    assert isinstance(make_local(exact).extract([PAGE], OPTS), Success)


def test_a_generation_stopped_at_the_deadline_is_a_timeout() -> None:
    runner = FakeRunner([Answer('{"schema', StopReason.DEADLINE, 880.0), Answer(good())])
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TIMEOUT)
    assert len(runner.calls) == 1
    assert body(attempts_of(outcome)[0])["text"] == '{"schema'


def test_a_truncated_answer_after_the_limit_is_a_timeout() -> None:
    runner = FakeRunner([Answer("{", StopReason.LENGTH, 901.0)], load_seconds=0.0)
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TIMEOUT)
    (only,) = attempts_of(outcome)
    assert (only.outcome, body(only)["finish_reason"]) == ("timeout", "length")


def test_the_limit_covers_all_attempts_of_a_document() -> None:
    runner = FakeRunner([Answer(broken(), seconds=450.0)] * 3, load_seconds=0.0)
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TIMEOUT)
    assert len(runner.calls) == 2  # nothing is left for the third
    assert [a.outcome for a in attempts_of(outcome)] == ["malformed", "malformed"]
    assert "attempt 3" in outcome.detail
    assert len(set(runner.deadlines)) == 1


# --- what is not asked again -------------------------------------------------------------


@pytest.mark.parametrize("before", [0, 1])
def test_a_truncated_answer_is_not_asked_again(before: int) -> None:
    script = [Answer(broken())] * before + [Answer("{", StopReason.LENGTH), Answer(good())]
    runner = FakeRunner(script)
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.TRUNCATED)
    assert len(runner.calls) == before + 1
    assert [a.outcome for a in attempts_of(outcome)] == ["malformed"] * before + ["truncated"]


@pytest.mark.parametrize("before", [0, 1])
def test_an_exception_of_the_runner_is_not_asked_again(
    before: int, capsys: pytest.CaptureFixture[str]
) -> None:
    error = RuntimeError("out of memory in /somewhere/weights")
    runner = FakeRunner([*[Answer(broken())] * before, Answer(error=error), Answer(good())])
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.PROVIDER_ERROR)
    assert len(runner.calls) == before + 1
    found = attempts_of(outcome)
    assert [a.outcome for a in found] == ["malformed"] * before + ["provider_error"]
    # The message (it can name a folder) is for the terminal only.
    assert "RuntimeError" in outcome.detail
    assert "/somewhere" not in outcome.detail
    assert b"/somewhere" not in (outcome.raw_response or b"")
    assert "/somewhere" in capsys.readouterr().err


def test_a_model_that_does_not_load_is_a_provider_error() -> None:
    runner = FakeRunner([Answer(good())], load_error=OSError("/somewhere"))
    outcome = failure(make_local(runner).extract([PAGE], OPTS), FailureKind.PROVIDER_ERROR)
    assert runner.calls == []
    assert outcome.raw_response is None
    assert "OSError" in outcome.detail
    assert "/somewhere" not in outcome.detail


@pytest.mark.parametrize("where", ["load", "generate"])
def test_an_interruption_goes_on(where: str) -> None:
    stop = KeyboardInterrupt()
    runner = FakeRunner([Answer(error=stop)], load_error=stop if where == "load" else None)
    with pytest.raises(KeyboardInterrupt):
        make_local(runner).extract([PAGE], OPTS)


def test_the_raw_response_holds_what_the_runner_gave_and_no_prompt() -> None:
    runner = FakeRunner([Answer(broken()), Answer(good())])
    outcome = make_local(runner).extract([PAGE], OPTS)
    first, second = (body(a) for a in attempts_of(outcome))
    assert set(first) == {
        "text",
        "finish_reason",
        "input_tokens",
        "output_tokens",
        "seconds",
        "peak_memory_bytes",
        "images",
        "load_seconds",
    }
    assert set(second) == set(first) - {"load_seconds"}
    assert first["images"] == [{"received": [300, 420], "used": [1344, 1872], "tokens": 1092}]
    raw = (outcome.raw_response or b"").decode()
    assert "You read the page images" not in raw
    assert "was checked by a program" not in raw


def test_an_answer_that_is_not_json_data_is_reported_without_a_raw_response() -> None:
    runner = FakeRunner([Answer(good(), seconds=float("nan"))])
    runner.clock.now = 0.0
    outcome = make_local(runner).extract([PAGE], OPTS)
    assert failure(outcome, FailureKind.PROVIDER_ERROR).raw_response is None
    assert outcome.usage is not None


def test_a_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        make_local(FakeRunner([]), 0)


# --- the problem list --------------------------------------------------------------------


def test_semantic_problems_are_grouped_with_places_in_the_answer() -> None:
    data = json.loads(good(2))
    data["lines"][1]["qty"]["value"] = " "
    data["lines"][1]["page"] = 3
    data["header"]["tax_amount"] = {
        "status": "unreadable",
        "value": "1",
        "evidence_text": None,
        "page": 1,
    }
    found = answer_problems(json.dumps(data), 2, "detail")
    assert {p.place for p in found} == {"lines[1].qty", "lines[1].page", "header.tax_amount"}
    assert "line:" not in problem_text(found)
    assert "1..2" in problem_text(found)


def test_a_line_page_below_one_and_an_other_with_content_are_listed() -> None:
    data = json.loads(good(2))
    data["lines"][1]["page"] = 0
    assert [p.place for p in answer_problems(json.dumps(data), 2, "x")] == ["lines[1].page"]
    data = json.loads(good(1))
    data["doc_type"] = "other"
    places = {p.place for p in answer_problems(json.dumps(data), 1, "x")}
    assert "lines" in places
    assert "header.doc_number" in places


def test_a_line_page_below_one_hides_no_other_problem() -> None:
    data = json.loads(broken())
    data["lines"][0]["page"] = 0
    text = json.dumps(data, ensure_ascii=False)
    before = answer_problems(broken(), 1, "x")
    found = answer_problems(text, 1, "x")
    assert len(found) == len(before) + 1
    assert set(found) > set(before)
    _first, second, third = three_inputs([text, text, text]).calls
    for place in (*BROKEN_PLACES, "lines[0].page"):
        assert place in second[-1].text
        assert place in third[0].text


def test_shape_problems_are_all_listed() -> None:
    data = json.loads(good())
    for name in LINE_FIELDS:
        del data["lines"][0][name]["page"]
    data["lines"][0]["qty"]["status"] = "maybe"
    text = problem_text(answer_problems(json.dumps(data), 1, "x"))
    for name in LINE_FIELDS:
        assert f"lines[0].{name}.page" in text
    assert "lines[0].qty.status" in text
    assert text.count("\n") == 1  # two kinds, one entry each


@pytest.mark.parametrize("text", ["", "{", "[1", "nonsense"])
def test_text_that_is_not_json_is_one_problem(text: str) -> None:
    (only,) = answer_problems(text, 1, "x")
    assert "not JSON" in only.kind


def test_the_detail_of_the_check_is_used_when_nothing_else_is_found() -> None:
    assert answer_problems(good(), 1, "refused for a new reason") == [
        Problem("refused for a new reason", "")
    ]


def test_the_problem_text_has_an_upper_limit_and_counts_the_rest() -> None:
    many = [Problem("no value", f"lines[{n}].qty") for n in range(2000)]
    text = problem_text([*many, Problem("k" * 5000, "header.po_number")])
    assert len(text) <= PROBLEM_TEXT_LIMIT
    shown = text.count("lines[")
    assert 100 < shown < 2000
    # Every place that is not shown is counted.
    assert text.endswith(f"- and {2001 - shown} more")
    few = problem_text(many[:9])
    assert few.count("lines[") == 9
    assert "more" not in few


# --- the schema's order and the texts ----------------------------------------------------


def test_the_reordered_schema_is_equal_and_follows_the_declared_order() -> None:
    original = model_output_schema()
    assert list(properties(original, None)) != list(ModelExtraction.model_fields)
    changed = ordered_schema(original)
    assert changed == original
    assert original == model_output_schema()  # the argument is not changed
    declared: dict[str | None, type[BaseModel]] = {
        None: ModelExtraction,
        "ModelField": ModelField,
        "ModelHeader": ModelHeader,
        "ModelLine": ModelLine,
    }
    for name, model in declared.items():
        assert list(properties(changed, name)) == list(model.model_fields)
    assert list(properties(changed, "ModelField"))[:2] == ["status", "value"]
    assert tuple(properties(changed, "ModelHeader")) == HEADER_FIELDS


def properties(schema: dict[str, object], name: str | None) -> dict[str, object]:
    holder: object = schema
    if name is not None:
        defs = schema["$defs"]
        assert isinstance(defs, dict)
        holder = defs[name]
    assert isinstance(holder, dict)
    found = holder["properties"]
    assert isinstance(found, dict)
    return found


def test_an_object_whose_required_list_differs_keeps_its_order() -> None:
    schema: dict[str, object] = {"properties": {"b": {}, "a": {}}, "required": ["a"]}
    assert list(properties(ordered_schema(schema), None)) == ["b", "a"]


@pytest.mark.parametrize("version", ["v99", "../v1", "local_v1", ""])
def test_unknown_local_texts_are_refused(version: str) -> None:
    with pytest.raises(ValueError, match=r"not v1, v2|cannot be read"):
        load_local_texts(version)
