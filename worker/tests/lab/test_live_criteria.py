import pytest

from tessa_api.schemas.enums import VerdictTier
from tessa_worker.lab.live.criteria import (
    CriterionInputError,
    criterion_entry,
    kind_of_entry,
    overall_passed,
    problem_dict,
    result_dict,
)
from tessa_worker.lab.simulate.criteria_checks import JUDGE_UNAVAILABLE, judge_outcome
from tessa_worker.lab.simulate.outcomes import failed, passed


def test_a_kind_and_a_value_make_a_typed_entry() -> None:
    assert criterion_entry({"kind": "text", "value": " not /error/i "}) == "text: not /error/i"
    assert criterion_entry({"kind": "DB", "value": 'rooms {"id": 1}'}) == 'db: rooms {"id": 1}'


def test_a_full_source_is_taken_as_it_is() -> None:
    assert criterion_entry({"source": " tool: create_request "}) == "tool: create_request"


@pytest.mark.parametrize(
    "item",
    [{}, {"kind": "nonsense", "value": "x"}, {"kind": "text"}, {"kind": "text", "value": "  "}],
    ids=["empty", "unknown kind", "no value", "blank value"],
)
def test_an_item_without_a_kind_or_a_value_is_refused(item: dict[str, str]) -> None:
    with pytest.raises(CriterionInputError):
        criterion_entry(item)


def test_the_kind_comes_from_the_prefix_and_defaults_to_judge() -> None:
    assert kind_of_entry("db: rooms") == "db"
    assert kind_of_entry("Tool: create_request") == "tool"
    assert kind_of_entry("the reply is polite") == "judge"
    assert kind_of_entry("unknown: thing") == "judge"


def test_a_judge_criterion_is_never_decided() -> None:
    outcome = judge_outcome()
    assert outcome.status.value == "uncertain"
    assert outcome.reason_code == JUDGE_UNAVAILABLE
    assert outcome.tier is VerdictTier.code
    assert "grading ladder" in outcome.message


def test_a_result_row_names_the_criterion_and_its_outcome() -> None:
    row = result_dict(2, "text: hello", "text", passed(VerdictTier.code, "a reply contains", "ok"))
    assert row == {
        "index": 2,
        "criterion": "text: hello",
        "kind": "text",
        "status": "pass",
        "code": "ok",
        "message": "a reply contains",
    }


def test_a_malformed_item_is_reported_as_uncertain() -> None:
    row = problem_dict(1, "{'kind': 'x'}", "criterion_malformed", "the criterion needs a value")
    assert row["status"] == "uncertain"
    assert row["kind"] == "unknown"
    assert row["code"] == "criterion_malformed"


def test_all_passing_criteria_pass() -> None:
    assert overall_passed(["pass", "pass"]) is True


def test_one_failure_fails_the_check_whatever_else_happened() -> None:
    outcome = failed(VerdictTier.code, "no reply contains", "text_missing")
    assert overall_passed(["pass", outcome.status.value, "uncertain"]) is False


@pytest.mark.parametrize(
    "statuses", [[], ["pass", "uncertain"], ["pass", "skipped"], ["uncertain"]], ids=str
)
def test_nothing_failed_but_something_is_open_means_unknown(statuses: list[str]) -> None:
    assert overall_passed(statuses) is None
