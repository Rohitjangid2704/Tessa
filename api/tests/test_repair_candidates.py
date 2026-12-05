import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from tessa_api.db.models import RunScenarioRow, ScenarioRow, StepRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import AdapterKind, ScenarioStatus, StepFailureCode
from tessa_api.schemas.repairs import RepairLinkCreate
from tessa_api.schemas.steps import BrowserStepResponse
from tessa_api.services.repair_candidates import (
    failure_of,
    feature_ids_of,
    last_attempt,
    newest_per_scenario,
    pending_repair,
    reason_of,
    verdict_status,
)

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def scenario(status: ScenarioStatus, provenance: dict[str, Any] | None = None) -> ScenarioRow:
    return ScenarioRow(
        id=new_id(), status=status, provenance=provenance, parsed={}, feature_id="rooms.book"
    )


def step(response: dict[str, Any] | None, ok: bool | None = False, **fields: Any) -> StepRow:
    return StepRow(
        id=new_id(),
        attempt=0,
        index=1,
        adapter=fields.pop("adapter", AdapterKind.browser),
        label="click selector=#book-room",
        response=response,
        tier0=fields.pop("tier0", {"passed": False, "failures": []}),
        ok=ok,
        started_at=NOW,
        finished_at=NOW,
        **fields,
    )


def run_scenario(run_id: uuid.UUID) -> RunScenarioRow:
    return RunScenarioRow(id=new_id(), run_id=run_id)


@pytest.mark.parametrize(
    ("status", "provenance", "expected"),
    [
        (ScenarioStatus.in_review, {"repaired_from": {}}, True),
        (ScenarioStatus.validating, {"repaired_from": {}}, True),
        (ScenarioStatus.accepted, {"repaired_from": {}}, False),
        (ScenarioStatus.rejected, {"repaired_from": {}}, False),
        (ScenarioStatus.in_review, {"authored_key": "a"}, False),
        (ScenarioStatus.in_review, None, False),
    ],
)
def test_only_a_version_that_waits_for_review_and_carries_the_mark_is_a_pending_repair(
    status: ScenarioStatus, provenance: dict[str, Any] | None, expected: bool
) -> None:
    assert pending_repair(scenario(status, provenance)) is expected


def test_the_last_attempt_is_the_highest_attempt_number() -> None:
    assert last_attempt([]) == 0
    assert last_attempt([{"attempt": 0}, {"attempt": 2}, {"attempt": 1}]) == 2
    assert last_attempt([{"status": "finished"}]) == 0


def test_a_verdict_status_is_read_only_when_it_is_text() -> None:
    assert verdict_status({"status": "fail"}) == "fail"
    assert verdict_status({"status": 3}) is None
    assert verdict_status(None) is None


def test_a_failed_browser_step_with_a_code_and_a_target_is_a_failure() -> None:
    failed = failure_of(
        step({"kind": "browser", "failure_code": "element_missing", "failed_target": "selector=#a"})
    )
    assert failed is not None
    assert failed.code is StepFailureCode.element_missing
    assert failed.selector == "selector=#a"


@pytest.mark.parametrize(
    "response",
    [
        None,
        {"kind": "browser"},
        {"kind": "browser", "failure_code": "element_missing"},
        {"kind": "browser", "failed_target": "selector=#a"},
        {"kind": "browser", "failure_code": "invented", "failed_target": "selector=#a"},
    ],
)
def test_a_step_without_a_usable_code_and_target_is_not_a_failure(
    response: dict[str, Any] | None,
) -> None:
    assert failure_of(step(response)) is None


def test_a_passed_step_and_a_step_of_another_adapter_are_not_failures() -> None:
    marked = {"kind": "browser", "failure_code": "element_missing", "failed_target": "x"}
    assert failure_of(step(marked, ok=True)) is None
    assert failure_of(step(marked, adapter=AdapterKind.http)) is None


def test_the_reason_is_the_first_code_check_message_cut_short() -> None:
    long = "x" * 500
    failures = [{"check": "status", "message": long, "expected": None, "actual": None}]
    assert reason_of(step(None, tier0={"passed": False, "failures": failures})) == "x" * 300
    assert reason_of(step(None)) is None


def test_feature_ids_start_with_the_feature_of_the_scenario() -> None:
    row = scenario(ScenarioStatus.accepted)
    row.parsed = {"feature_ids": ["rooms.list", "rooms.book"]}
    assert feature_ids_of(row) == ["rooms.book", "rooms.list"]
    row.parsed = {}
    assert feature_ids_of(row) == ["rooms.book"]


def test_a_scenario_is_judged_by_its_most_recent_run() -> None:
    newer, older = new_id(), new_id()
    shared = scenario(ScenarioStatus.accepted)
    other = scenario(ScenarioStatus.accepted)
    rows = [
        (run_scenario(older), shared),
        (run_scenario(newer), shared),
        (run_scenario(older), other),
    ]
    kept = newest_per_scenario(rows, {newer: 0, older: 1})
    assert sorted((item[0].run_id, item[1].id) for item in kept) == sorted(
        [(newer, shared.id), (older, other.id)]
    )


def test_the_failure_fields_of_a_browser_response_are_optional_so_old_steps_validate() -> None:
    old = BrowserStepResponse.model_validate(
        {
            "kind": "browser",
            "url": "http://x/",
            "title": None,
            "text_excerpt": None,
            "console": [],
            "dom_state": None,
        }
    )
    assert old.failure_code is None
    assert old.failed_target is None
    new = BrowserStepResponse.model_validate(
        {**old.model_dump(mode="json"), "failure_code": "element_not_visible"}
    )
    assert new.failure_code is StepFailureCode.element_not_visible


def test_the_failure_code_is_a_closed_set() -> None:
    assert {code.value for code in StepFailureCode} == {
        "element_missing",
        "element_not_visible",
        "other",
    }
    with pytest.raises(ValueError, match="failure_code"):
        BrowserStepResponse.model_validate(
            {
                "kind": "browser",
                "url": "http://x/",
                "title": None,
                "text_excerpt": None,
                "console": [],
                "dom_state": None,
                "failure_code": "made_up",
            }
        )


def test_the_link_body_takes_a_run_and_a_step_position_from_zero() -> None:
    body = RepairLinkCreate.model_validate({"run_id": str(new_id()), "step_index": 0})
    assert body.step_index == 0
    with pytest.raises(ValueError, match="step_index"):
        RepairLinkCreate.model_validate({"run_id": str(new_id()), "step_index": -1})
