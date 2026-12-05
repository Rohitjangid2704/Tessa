from uuid import uuid4

import pytest
from pydantic import JsonValue

from tessa_api.schemas.enums import Tier0Check
from tessa_api.schemas.oracles import GoldPoint
from tessa_api.schemas.scenario import HttpStep
from tessa_api.services.gold_interpolation import UnknownGoldKeyError
from tessa_worker.checks.tier0 import evaluate_tier0
from tessa_worker.truth.gold import interpolate_step
from tests.checks.support import CONTEXT, checks_of, http_expect, http_record

BODY: JsonValue = {
    "amount": 12.8,
    "total": "12.80",
    "name": "Rooms",
    "active": True,
    "none": None,
    "items": [{"price": 99.5}],
}


def evaluate(check: dict[str, JsonValue]) -> list[Tier0Check]:
    result = evaluate_tier0(
        http_record(body=BODY), http_expect(fields=[check], internal_ids=False), CONTEXT
    )
    return checks_of(result.failures)


@pytest.mark.parametrize(
    ("check", "passes"),
    [
        ({"path": "amount", "within": {"of": 12.5, "abs": 0.3}}, True),
        ({"path": "amount", "within": {"of": 12.5, "abs": 0.29}}, False),
        ({"path": "amount", "within": {"of": 12.8, "abs": 0}}, True),
        ({"path": "amount", "within": {"of": 12.5, "rel": 0.03}}, True),
        ({"path": "amount", "within": {"of": 12.5, "rel": 0.02}}, False),
        ({"path": "amount", "within": {"of": 12.5, "abs": 0.1, "rel": 0.03}}, True),
        ({"path": "amount", "within": {"of": 12.5, "abs": 0.4, "rel": 0.001}}, True),
        ({"path": "amount", "within": {"of": 12.5, "abs": 0.1, "rel": 0.001}}, False),
        ({"path": "total", "within": {"of": 12.5, "abs": 0.3}}, True),
        ({"path": "total", "within": {"of": "12.50", "abs": 0.3}}, True),
        ({"path": "total", "within": {"of": "12.50", "abs": 0.2}}, False),
        ({"path": "items[0].price", "within": {"of": 100, "abs": 0.5}}, True),
        ({"path": "items[0].price", "within": {"of": 100, "abs": 0.4}}, False),
        ({"path": "name", "within": {"of": 1, "abs": 1000}}, False),
        ({"path": "active", "within": {"of": 1, "abs": 1000}}, False),
        ({"path": "none", "within": {"of": 1, "abs": 1000}}, False),
        ({"path": "items", "within": {"of": 1, "abs": 1000}}, False),
        ({"path": "missing", "within": {"of": 1, "abs": 1000}}, False),
    ],
)
def test_within_truth_table(check: dict[str, JsonValue], passes: bool) -> None:
    failed = evaluate(check)
    assert (failed == []) is passes
    assert set(failed) <= {Tier0Check.fields}


def test_a_miss_reports_the_path_the_value_the_target_and_the_limit() -> None:
    check: dict[str, JsonValue] = {"path": "amount", "within": {"of": 12.5, "abs": 0.25}}
    [failure] = evaluate_tier0(
        http_record(body=BODY), http_expect(fields=[check], internal_ids=False), CONTEXT
    ).failures
    assert failure.check is Tier0Check.fields
    assert "amount" in failure.message
    assert "12.8" in failure.message
    assert "12.5" in failure.message
    assert "0.25" in failure.message
    assert failure.expected == "within abs 0.25 of 12.5"
    assert failure.actual == 12.8


def test_a_value_that_is_not_a_number_reports_the_value_the_target_and_the_limit() -> None:
    check: dict[str, JsonValue] = {"path": "name", "within": {"of": 12.5, "abs": 0.25}}
    [failure] = evaluate_tier0(
        http_record(body=BODY), http_expect(fields=[check], internal_ids=False), CONTEXT
    ).failures
    assert failure.check is Tier0Check.fields
    assert "name" in failure.message
    assert "Rooms" in failure.message
    assert "12.5" in failure.message
    assert "0.25" in failure.message
    assert "not a number" in failure.message
    assert failure.actual == "Rooms"


def test_a_tolerance_and_a_range_are_judged_independently() -> None:
    check: dict[str, JsonValue] = {
        "path": "amount",
        "gte": 20,
        "within": {"of": 12.5, "abs": 0.1},
    }
    failures = evaluate_tier0(
        http_record(body=BODY), http_expect(fields=[check], internal_ids=False), CONTEXT
    ).failures
    assert len(failures) == 2


def gold_point(key: str, value: JsonValue) -> GoldPoint:
    return GoldPoint(key=key, value=value, oracle_result_id=uuid4(), rendered=str(value))


def step_with_target(target: JsonValue) -> HttpStep:
    return HttpStep.model_validate(
        {
            "adapter": "http",
            "request": {"method": "GET", "path": "/api/total"},
            "expect": {
                "fields": [{"path": "total", "within": {"of": target, "abs": 0.01}}],
            },
        }
    )


@pytest.mark.parametrize("value", [12.5, 12, "12.50"])
def test_a_gold_reference_in_the_target_is_replaced_by_the_gold_value(value: JsonValue) -> None:
    gold = {"expected_total": gold_point("expected_total", value)}
    interpolated = interpolate_step(step_with_target("${gold.expected_total}"), gold).step
    assert isinstance(interpolated, HttpStep)
    within = interpolated.expect.fields[0].within
    assert within is not None
    assert within.of == value
    assert within.abs == 0.01


def test_a_literal_target_is_left_alone() -> None:
    interpolated = interpolate_step(step_with_target(12.5), {}).step
    assert isinstance(interpolated, HttpStep)
    within = interpolated.expect.fields[0].within
    assert within is not None
    assert within.of == 12.5


def test_a_gold_reference_to_an_unknown_key_is_reported() -> None:
    with pytest.raises(UnknownGoldKeyError):
        interpolate_step(step_with_target("${gold.expected_total}"), {})
