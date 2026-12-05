import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from tessa_api.errors import ApiError
from tessa_api.schemas.enums import FindingClass, Severity
from tessa_api.schemas.gate import (
    DEFAULT_GATE_POLICY,
    SEVERITIES_LOW_TO_HIGH,
    GatePolicy,
)
from tessa_api.schemas.schedules import ScheduleCreate, ScheduleUpdate
from tessa_api.services.findings.severity import SEVERITY_ORDER
from tessa_api.services.gate_policy import (
    WAIVER_DEFAULT_DAYS,
    WAIVER_MAX_DAYS,
    checked_waiver_expiry,
    effective_policy,
    waiver_is_valid,
)
from tessa_api.services.schedule_rules import ScheduleValues, merge_update

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
BLOCKING = {
    FindingClass.wrong_result,
    FindingClass.security_boundary,
    FindingClass.server_error,
    FindingClass.safety_claim,
}
ADVISING = set(FindingClass) - BLOCKING


def strict_policy() -> GatePolicy:
    return GatePolicy(
        block_classes=[*BLOCKING, FindingClass.contract],
        advise_classes=[FindingClass.performance],
        block_min_severity=Severity.medium,
        shadow_passes_required=5,
        block_uncertain=False,
    )


def test_the_default_policy_blocks_four_classes_and_advises_every_other() -> None:
    assert set(DEFAULT_GATE_POLICY.block_classes) == BLOCKING
    assert set(DEFAULT_GATE_POLICY.advise_classes) == ADVISING
    listed = {*DEFAULT_GATE_POLICY.block_classes, *DEFAULT_GATE_POLICY.advise_classes}
    assert listed == set(FindingClass)


def test_the_default_policy_only_advises_contract_invariant_and_flaky_findings() -> None:
    for advisory in (
        FindingClass.contract,
        FindingClass.invariant_violation,
        FindingClass.flaky,
    ):
        assert advisory in DEFAULT_GATE_POLICY.advise_classes
        assert not DEFAULT_GATE_POLICY.blocks(advisory, Severity.critical)


def test_the_default_policy_values() -> None:
    assert DEFAULT_GATE_POLICY.block_min_severity is Severity.low
    assert DEFAULT_GATE_POLICY.shadow_passes_required == 3
    assert DEFAULT_GATE_POLICY.block_uncertain is True


def test_a_class_cannot_be_in_both_lists() -> None:
    with pytest.raises(ValidationError) as caught:
        GatePolicy(
            block_classes=[FindingClass.wrong_result, FindingClass.flaky],
            advise_classes=[FindingClass.flaky],
        )
    assert "flaky" in str(caught.value)


@pytest.mark.parametrize("name", ["block_classes", "advise_classes"])
def test_a_class_cannot_be_listed_twice(name: str) -> None:
    fields: dict[str, list[FindingClass]] = {"block_classes": [], "advise_classes": []}
    fields[name] = [FindingClass.performance, FindingClass.performance]
    with pytest.raises(ValidationError):
        GatePolicy.model_validate(fields)


@pytest.mark.parametrize(("passes", "valid"), [(0, False), (1, True), (20, True), (21, False)])
def test_shadow_passes_stay_between_one_and_twenty(passes: int, valid: bool) -> None:
    fields: dict[str, Any] = {
        "block_classes": [],
        "advise_classes": [],
        "shadow_passes_required": passes,
    }
    if valid:
        assert GatePolicy.model_validate(fields).shadow_passes_required == passes
    else:
        with pytest.raises(ValidationError):
            GatePolicy.model_validate(fields)


def test_an_unknown_field_or_class_is_refused() -> None:
    with pytest.raises(ValidationError):
        GatePolicy.model_validate({"block_classes": [], "advise_classes": [], "other": 1})
    with pytest.raises(ValidationError):
        GatePolicy.model_validate({"block_classes": ["not_a_class"], "advise_classes": []})


def test_a_blocking_class_blocks_from_the_minimum_severity_up() -> None:
    policy = strict_policy()
    assert not policy.blocks(FindingClass.wrong_result, Severity.low)
    assert policy.blocks(FindingClass.wrong_result, Severity.medium)
    assert policy.blocks(FindingClass.contract, Severity.critical)


def test_advising_and_unlisted_classes_never_block() -> None:
    policy = strict_policy()
    assert not policy.blocks(FindingClass.performance, Severity.critical)
    assert FindingClass.flaky not in policy.block_classes + policy.advise_classes
    assert not policy.blocks(FindingClass.flaky, Severity.critical)


def test_the_severity_order_of_the_policy_matches_the_findings_service() -> None:
    assert SEVERITIES_LOW_TO_HIGH == SEVERITY_ORDER


def test_no_policy_means_the_default() -> None:
    assert effective_policy(None) is DEFAULT_GATE_POLICY


def test_a_policy_object_is_returned_as_it_is() -> None:
    policy = strict_policy()
    assert effective_policy(policy) is policy


def test_a_stored_policy_is_read_back_whole() -> None:
    policy = strict_policy()
    assert effective_policy(policy.model_dump(mode="json")) == policy


def test_a_stored_policy_that_breaks_the_rules_raises() -> None:
    stored = {"block_classes": ["flaky"], "advise_classes": ["flaky"]}
    with pytest.raises(ValidationError):
        effective_policy(stored)


def test_a_waiver_is_valid_only_before_its_expiry() -> None:
    assert waiver_is_valid(NOW + timedelta(seconds=1), NOW)
    assert not waiver_is_valid(NOW, NOW)
    assert not waiver_is_valid(NOW - timedelta(days=1), NOW)


def test_a_known_gap_without_an_expiry_counts_as_expired() -> None:
    assert not waiver_is_valid(None, NOW)


def test_the_default_waiver_runs_ninety_days_and_the_limit_is_a_year() -> None:
    assert WAIVER_DEFAULT_DAYS == 90
    assert WAIVER_MAX_DAYS == 365
    assert checked_waiver_expiry(None, NOW) == NOW + timedelta(days=90)


def test_a_waiver_expiry_outside_the_limits_is_refused() -> None:
    for requested in (NOW, NOW + timedelta(days=366)):
        with pytest.raises(ApiError) as caught:
            checked_waiver_expiry(requested, NOW)
        assert caught.value.details[0].code == "waiver_expiry_invalid"
    assert checked_waiver_expiry(NOW + timedelta(days=365), NOW) == NOW + timedelta(days=365)


def test_a_schedule_has_no_policy_until_one_is_given() -> None:
    body = ScheduleCreate(plan_id=uuid.uuid4(), cron="0 2 * * *")
    assert body.policy is None
    assert ScheduleValues.from_create(body).policy is None


def test_a_schedule_update_sets_keeps_and_resets_the_policy() -> None:
    created = ScheduleCreate(plan_id=uuid.uuid4(), cron="0 2 * * *")
    current = ScheduleValues.from_create(created)
    policy = strict_policy()
    with_policy = merge_update(current, ScheduleUpdate(policy=policy))
    assert with_policy.policy == policy
    assert merge_update(with_policy, ScheduleUpdate(enabled=False)).policy == policy
    assert merge_update(with_policy, ScheduleUpdate(policy=None)).policy is None
