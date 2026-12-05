from uuid import uuid4

import pytest
from pydantic import JsonValue

from tessa_api.schemas.enums import VerdictStatus
from tessa_api.schemas.oracles import GoldPoint
from tessa_api.schemas.scenario import DbExpect
from tessa_api.schemas.within import column_tolerance
from tessa_api.services.gold_interpolation import UnknownGoldKeyError
from tessa_worker.truth.db_expectation import evaluate_db_expectation, expectation_holds
from tessa_worker.truth.step_checks import interpolated_expectation


def expectation(first_row: dict[str, JsonValue]) -> DbExpect:
    return DbExpect.model_validate({"first_row": first_row})


def total_within(of: JsonValue, **limits: float) -> dict[str, JsonValue]:
    within: dict[str, JsonValue] = {"of": of, **limits}
    return {"total": {"within": within}}


@pytest.mark.parametrize(
    ("actual", "of", "limits", "passes"),
    [
        (12.5, 12.49, {"abs": 0.02}, True),
        (12.5, 12.49, {"abs": 0.01}, True),
        (12.5, 12.49, {"abs": 0.009}, False),
        ("12.50", 12.49, {"abs": 0.02}, True),
        ("12.50", "12.49", {"abs": 0.009}, False),
        (101, 100, {"rel": 0.01}, True),
        (102, 100, {"rel": 0.01}, False),
        (102, 100, {"abs": 1, "rel": 0.05}, True),
        ("abc", 100, {"abs": 1000}, False),
        (None, 100, {"abs": 1000}, False),
        (True, 1, {"abs": 1000}, False),
    ],
)
def test_a_tolerance_column_holds_within_its_limits(
    actual: JsonValue, of: JsonValue, limits: dict[str, float], passes: bool
) -> None:
    expect = expectation(total_within(of, **limits))
    checks = evaluate_db_expectation(expect, [{"total": actual}], False, None)
    [check] = checks
    assert check.name == "first_row.total"
    assert check.status is (VerdictStatus.pass_ if passes else VerdictStatus.fail)
    assert check.actual == actual
    assert expectation_holds(expect, [{"total": actual}], False) is passes


def test_the_check_reports_the_tolerance_as_expected() -> None:
    expect = expectation(total_within(12.49, abs=0.02))
    [check] = evaluate_db_expectation(expect, [{"total": 12.5}], False, None)
    assert check.expected == "within abs 0.02 of 12.49"


def test_a_missing_column_or_row_fails_the_tolerance() -> None:
    expect = expectation(total_within(1, abs=1))
    no_rows: list[dict[str, JsonValue]] = []
    other_column: list[dict[str, JsonValue]] = [{"other": 1}]
    for rows in (no_rows, other_column):
        [check] = evaluate_db_expectation(expect, rows, False, None)
        assert check.status is VerdictStatus.fail
        assert check.actual is None


def test_scalar_and_tolerance_columns_are_judged_together() -> None:
    expect = expectation({"status": "open", **total_within(10, abs=0.5)})
    rows: list[dict[str, JsonValue]] = [{"status": "open", "total": 10.4}]
    checks = evaluate_db_expectation(expect, rows, False, None)
    assert [check.name for check in checks] == ["first_row.status", "first_row.total"]
    assert all(check.status is VerdictStatus.pass_ for check in checks)
    wrong: list[dict[str, JsonValue]] = [{"status": "closed", "total": 10.4}]
    statuses = [check.status for check in evaluate_db_expectation(expect, wrong, False, None)]
    assert statuses == [VerdictStatus.fail, VerdictStatus.pass_]


def gold_point(key: str, value: JsonValue) -> GoldPoint:
    return GoldPoint(key=key, value=value, oracle_result_id=uuid4(), rendered=str(value))


@pytest.mark.parametrize("value", [12.5, 12, "12.50"])
def test_a_gold_reference_in_the_target_is_replaced_by_the_gold_value(value: JsonValue) -> None:
    expect = expectation(total_within("${gold.expected_total}", abs=0.01))
    gold = {"expected_total": gold_point("expected_total", value)}
    interpolated = interpolated_expectation(expect, gold)
    tolerance = column_tolerance(interpolated.first_row["total"])
    assert tolerance is not None
    assert tolerance.of == value
    assert tolerance.abs == 0.01


def test_an_interpolated_target_is_judged_against_the_rows() -> None:
    expect = expectation(total_within("${gold.expected_total}", abs=0.01))
    gold = {"expected_total": gold_point("expected_total", "12.50")}
    interpolated = interpolated_expectation(expect, gold)
    assert expectation_holds(interpolated, [{"total": 12.505}], False) is True
    assert expectation_holds(interpolated, [{"total": 12.52}], False) is False


def test_a_gold_reference_to_an_unknown_key_is_reported() -> None:
    expect = expectation(total_within("${gold.expected_total}", abs=0.01))
    with pytest.raises(UnknownGoldKeyError):
        interpolated_expectation(expect, {})
