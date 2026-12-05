from typing import Any

import pytest
from pydantic import ValidationError

from tessa_api.schemas.scenario import DbExpect, FieldCheck, HttpExpect
from tessa_api.schemas.within import Within, finite_decimal
from tessa_api.services.within_check import within_holds


def tolerance(**fields: Any) -> Within:
    return Within.model_validate(fields)


@pytest.mark.parametrize(
    ("actual", "of", "abs_limit", "rel_limit", "holds"),
    [
        (12.5, 12.5, 0.0, None, True),
        (12.74, 12.5, 0.25, None, True),
        (12.75, 12.5, 0.25, None, True),
        (12.76, 12.5, 0.25, None, False),
        (12.25, 12.5, 0.25, None, True),
        (12.24, 12.5, 0.25, None, False),
        (101, 100, None, 0.01, True),
        (101.01, 100, None, 0.01, False),
        (-101, -100, None, 0.01, True),
        (-101.01, -100, None, 0.01, False),
        (105, 100, 2, 0.1, True),
        (111, 100, 2, 0.1, False),
        (101.5, 100, 2, 0.001, True),
        (0.5, 0, 0.5, 0.5, True),
        (0.6, 0, None, 0.5, False),
        ("12.50", 12.5, 0.01, None, True),
        ("12.80", 12.5, 0.01, None, False),
        (12.5, "12.50", 0.01, None, True),
        ("12.52", "12.50", 0.02, None, True),
        (7, 7, 0, None, True),
        (8, 7, 0, None, False),
    ],
)
def test_the_limit_is_the_larger_of_abs_and_rel_times_the_target(
    actual: object,
    of: float | str,
    abs_limit: float | None,
    rel_limit: float | None,
    holds: bool,
) -> None:
    spec = tolerance(of=of, abs=abs_limit, rel=rel_limit)
    assert within_holds(actual, spec.of, spec).holds is holds


def test_the_comparison_is_exact_decimal_arithmetic() -> None:
    spec = tolerance(of="12345678901234567890.11", abs=0.01)
    assert within_holds("12345678901234567890.12", spec.of, spec).holds is True
    assert within_holds("12345678901234567890.13", spec.of, spec).holds is False


@pytest.mark.parametrize(
    "actual",
    [None, True, False, "abc", "", "NaN", "Infinity", "1,5", [1], {"a": 1}, float("inf")],
)
def test_a_value_that_is_not_a_number_never_holds(actual: object) -> None:
    spec = tolerance(of=10, abs=1000)
    result = within_holds(actual, spec.of, spec)
    assert result.holds is False
    assert "not a number" in result.message
    assert result.difference is None


def test_the_message_of_a_non_numeric_value_names_the_value_the_target_and_the_limit() -> None:
    spec = tolerance(of=12.5, abs=0.25)
    result = within_holds("abc", spec.of, spec)
    assert '"abc"' in result.message
    assert "12.5" in result.message
    assert "0.25" in result.message
    assert result.expectation == "within abs 0.25 of 12.5"


def test_the_message_of_a_miss_names_the_distance_and_the_limit() -> None:
    spec = tolerance(of="100", rel=0.01)
    result = within_holds(103, spec.of, spec)
    assert result.holds is False
    assert "103" in result.message
    assert "3" in result.message
    assert "above the limit 1" in result.message
    assert result.expectation == "within rel 0.01 of 100"


def test_a_target_that_is_not_a_number_never_holds() -> None:
    spec = tolerance(of="${gold.total}", abs=1)
    result = within_holds(5, spec.of, spec)
    assert result.holds is False
    assert "${gold.total}" in result.message


def test_a_non_numeric_value_is_rejected_by_the_decimal_conversion() -> None:
    assert finite_decimal(True) is None
    assert finite_decimal("1e5000") is None
    assert finite_decimal(float("nan")) is None
    assert finite_decimal(" 12.50 ") is not None
    assert finite_decimal(0.1) == finite_decimal("0.1")


@pytest.mark.parametrize(
    "fields",
    [
        {"of": 1},
        {"of": 1, "abs": None, "rel": None},
        {"of": 1, "abs": -0.1},
        {"of": 1, "rel": -1},
        {"of": 1, "abs": float("nan")},
        {"of": 1, "rel": float("inf")},
        {"of": 1, "abs": True},
        {"of": 1, "abs": "0.1"},
        {"of": True, "abs": 1},
        {"of": None, "abs": 1},
        {"of": [1], "abs": 1},
        {"of": "abc", "abs": 1},
        {"of": "", "abs": 1},
        {"of": float("nan"), "abs": 1},
        {"abs": 1},
        {"of": 1, "abs": 1, "other": 1},
    ],
)
def test_a_tolerance_needs_a_number_and_a_finite_non_negative_limit(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Within.model_validate(fields)


@pytest.mark.parametrize(
    "fields",
    [
        {"of": 1, "abs": 0},
        {"of": 1.5, "rel": 0.1},
        {"of": "12.50", "abs": 0.01},
        {"of": "${gold.expected_total}", "abs": 0.01, "rel": 0.001},
        {"of": -3, "abs": 1},
    ],
)
def test_a_tolerance_accepts_numbers_numeric_strings_and_gold_references(
    fields: dict[str, Any],
) -> None:
    Within.model_validate(fields)


def test_a_field_check_can_assert_only_a_tolerance() -> None:
    check = FieldCheck.model_validate({"path": "total", "within": {"of": 12.5, "abs": 0.01}})
    assert check.within is not None
    assert check.within.of == 12.5


def test_a_field_check_cannot_combine_within_with_equals() -> None:
    with pytest.raises(ValidationError) as caught:
        FieldCheck.model_validate(
            {"path": "total", "equals": 12.5, "within": {"of": 12.5, "abs": 0.01}}
        )
    assert [error["type"] for error in caught.value.errors()] == ["field_check_within_with_equals"]


def test_a_tolerance_inside_a_field_check_is_validated() -> None:
    with pytest.raises(ValidationError):
        HttpExpect.model_validate({"fields": [{"path": "total", "within": {"of": 1}}]})


def test_a_database_column_can_be_a_tolerance() -> None:
    expect = DbExpect.model_validate(
        {
            "first_row": {
                "status": "open",
                "total": {"within": {"of": "${gold.expected_total}", "abs": 0.01}},
            }
        }
    )
    assert expect.first_row["status"] == "open"


@pytest.mark.parametrize(
    ("first_row", "code"),
    [
        ({"total": {"within": {"of": 1}}}, "db_within_invalid"),
        ({"total": {"within": {"of": "abc", "abs": 1}}}, "db_within_invalid"),
        ({"total": {"within": 5}}, "db_within_invalid"),
        ({"total": {"within": {"of": 1, "abs": 1}, "extra": 1}}, "db_within_shape"),
    ],
)
def test_a_malformed_database_tolerance_is_rejected(first_row: dict[str, Any], code: str) -> None:
    with pytest.raises(ValidationError) as caught:
        DbExpect.model_validate({"first_row": first_row})
    assert [error["type"] for error in caught.value.errors()] == [code]


def test_a_tolerance_is_not_accepted_in_listed_rows() -> None:
    with pytest.raises(ValidationError) as caught:
        DbExpect.model_validate({"rows": [{"total": {"within": {"of": 1, "abs": 1}}}]})
    assert [error["type"] for error in caught.value.errors()] == ["db_within_rows"]
