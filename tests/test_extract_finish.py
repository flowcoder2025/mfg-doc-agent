"""The shared post-processing of model text (plan 5.1, K23; T-JOB 2's malformed half).

Every malformed case goes through ``parse_model_output`` as raw text: not JSON, a
shape error, each semantic check, and a line page below 1.
"""

import copy
import json
from pathlib import Path

import pytest
from mdcontract.enums import FailureKind
from mdcontract.extraction import ExtractionResult, ModelExtraction, to_stored

from mda.extract import Failure, ProviderMeta, Success
from mda.extract.finish import MalformedOutput, outcome_from_model_output, parse_model_output

EXAMPLE = (
    Path(__file__).resolve().parent.parent
    / "vendor"
    / "contract"
    / "examples"
    / "example_model_output_normal.json"
)


def example_text() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def example_data() -> dict[str, object]:
    data = json.loads(example_text())
    assert isinstance(data, dict)
    return data


def test_valid_text_gives_the_stored_shape() -> None:
    text = example_text()
    result = parse_model_output(text, 2)
    assert isinstance(result, ExtractionResult)
    assert result == to_stored(ModelExtraction.model_validate_json(text))
    assert [line.line_id for line in result.lines] == ["p1-1", "p1-2", "p2-1"]


def _mutated(change: str) -> str:
    data = copy.deepcopy(example_data())
    header = data["header"]
    lines = data["lines"]
    assert isinstance(header, dict)
    assert isinstance(lines, list)
    if change == "read_without_value":
        header["doc_number"]["value"] = "  "
    elif change == "value_without_read":
        header["due_date"]["value"] = "2026-11-30"
    elif change == "line_page_out_of_range":
        lines[2]["page"] = 3
    elif change == "field_page_out_of_range":
        header["doc_number"]["page"] = 5
    elif change == "other_with_content":
        data["doc_type"] = "other"
    elif change == "line_page_below_one":
        lines[0]["page"] = 0
    elif change == "missing_key":
        del header["po_number"]
    elif change == "extra_key":
        header["doc_number"]["bbox"] = None
    elif change == "page_as_text":
        header["doc_number"]["page"] = "1"
    else:
        raise AssertionError(change)
    return json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ("read_without_value", "semantic check: read_without_value at header.doc_number"),
        ("value_without_read", "semantic check: value_without_read at header.due_date"),
        ("line_page_out_of_range", "semantic check: page_out_of_range at line:p3-1"),
        ("field_page_out_of_range", "page_out_of_range at header.doc_number"),
        ("other_with_content", "semantic check: other_with_content"),
        ("line_page_below_one", "line ids: line page below 1"),
        ("missing_key", "shape check: 1 error(s): header.po_number"),
        ("extra_key", "shape check: 1 error(s): header.doc_number.bbox"),
        ("page_as_text", "shape check: 1 error(s): header.doc_number.page"),
    ],
)
def test_t_job_2_malformed_text_is_refused(change: str, says: str) -> None:
    with pytest.raises(MalformedOutput) as caught:
        parse_model_output(_mutated(change), 2)
    assert says in caught.value.detail


@pytest.mark.parametrize("text", ["", "not json", '{"schema_version": "1", "doc_type": ', "[]"])
def test_t_job_2_text_that_is_not_an_object(text: str) -> None:
    with pytest.raises(MalformedOutput) as caught:
        parse_model_output(text, 1)
    assert caught.value.detail.startswith(("not JSON", "shape check"))


def test_semantic_page_count_is_the_given_one() -> None:
    # Lines on page 2 are fine for two pages and out of range for one.
    parse_model_output(example_text(), 2)
    with pytest.raises(MalformedOutput):
        parse_model_output(example_text(), 1)


def test_outcome_keeps_the_raw_response_on_both_sides() -> None:
    meta = ProviderMeta("host.invalid", "model-x", "req-1")
    ok = outcome_from_model_output(example_text(), 2, b"raw-ok", {"input_tokens": 3}, meta)
    assert isinstance(ok, Success)
    assert ok.raw_response == b"raw-ok"
    assert ok.usage == {"input_tokens": 3}
    assert ok.provider_meta == meta
    bad = outcome_from_model_output("nope", 2, b"raw-bad", {"output_tokens": 1}, meta)
    assert isinstance(bad, Failure)
    assert bad.kind is FailureKind.MALFORMED
    assert bad.raw_response == b"raw-bad"
    assert bad.usage == {"output_tokens": 1}
    assert bad.provider_meta == meta


def test_many_problems_are_counted_not_all_listed() -> None:
    data = example_data()
    data["header"] = {}
    with pytest.raises(MalformedOutput) as caught:
        parse_model_output(json.dumps(data), 2)
    assert "12 error(s)" in caught.value.detail
    assert "and 7 more" in caught.value.detail
