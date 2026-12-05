from typing import Any

from tessa_api.schemas.explore_actions import ClickAction, ReadAction
from tessa_worker.adapters.browser_session.actions import (
    EXPLORE_ACTION_KEY,
    READ_NOOP_TEXT,
    browser_steps_for,
)
from tessa_worker.lab.explore.replay import recorded_actions

CLICK: dict[str, Any] = {
    "kind": "click",
    "target": {"role": "button", "name": "Send", "index": 0},
}
NAVIGATE: dict[str, Any] = {"kind": "navigate", "url": "/rooms"}
RowType = tuple[int, str, dict[str, Any] | None, bool | None]


def explore_row(index: int, action: dict[str, Any], ok: bool | None = True) -> RowType:
    return index, f"step {index}", {"action": "x", EXPLORE_ACTION_KEY: action}, ok


def test_a_step_that_did_not_complete_is_not_replayed() -> None:
    rows = [explore_row(1, NAVIGATE), explore_row(2, CLICK, ok=False), explore_row(3, CLICK)]
    assert [item.index for item in recorded_actions(rows, 3)] == [1, 3]


def test_a_step_with_an_unknown_outcome_is_still_replayed() -> None:
    assert [item.index for item in recorded_actions([explore_row(1, NAVIGATE, None)], 1)] == [1]


def test_steps_after_the_claim_are_left_out_and_rows_are_ordered() -> None:
    rows = [explore_row(4, CLICK), explore_row(1, NAVIGATE), explore_row(2, CLICK)]
    assert [item.index for item in recorded_actions(rows, 2)] == [1, 2]


def test_a_sign_in_step_has_no_explore_action_and_is_skipped() -> None:
    sign_in: RowType = (0, "Open the sign in page", {"action": "goto", "url": "/login"}, True)
    assert recorded_actions([sign_in, explore_row(1, NAVIGATE)], 1)[0].index == 1
    assert len(recorded_actions([sign_in], 5)) == 0


def test_an_action_that_does_not_validate_is_skipped() -> None:
    broken = explore_row(1, {"kind": "click"})
    assert recorded_actions([broken], 1) == []


def test_a_read_action_builds_a_step_the_browser_adapter_accepts() -> None:
    steps = browser_steps_for(ReadAction(kind="read"), "https://qa.example.com/rooms")
    assert len(steps) == 1
    assert steps[0].action == "wait_for"
    assert steps[0].expect.dom_state is not None
    assert steps[0].expect.dom_state.text_not_contains == [READ_NOOP_TEXT]


def test_a_click_still_targets_the_element_by_role_and_name() -> None:
    action = ClickAction.model_validate(CLICK)
    steps = browser_steps_for(action, "https://qa.example.com/rooms")
    assert steps[0].target is not None
    assert steps[0].target.selector == 'role=button[name="Send"] >> nth=0'
