import uuid

from tessa_api.schemas.explore_actions import (
    ClickAction,
    ElementRef,
    FinishAction,
    NavigateAction,
    ReadAction,
    TypeAction,
)
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_worker.lab.live.scenario_doc import (
    FOLDER,
    relative_address,
    scenario_document,
    scenario_key,
    scenario_path,
    scenario_title,
    step_documents,
    target_document,
)

SESSION_ID = uuid.UUID("0198f6f2-4c2a-7d10-9c1e-6a4f0d3b8e11")
SEND = ElementRef(role="button", name="Send")
LOGIN_STEP = {
    "adapter": "browser",
    "label": "Open the sign in page",
    "action": "goto",
    "url": "/login",
}


def test_the_key_and_the_path_follow_the_session() -> None:
    key = scenario_key(SESSION_ID)
    assert key == "live-0198f6f24c2a"
    assert scenario_path(key) == f"{FOLDER}live-0198f6f24c2a.yaml"


def test_a_given_title_wins_and_the_goal_is_the_fallback() -> None:
    assert scenario_title("find  the   rooms", None) == "Live session: find the rooms"
    assert scenario_title("anything", "  Book a room ") == "Book a room"
    assert len(scenario_title("g" * 500, None)) == 200


def test_an_address_on_the_target_keeps_only_its_path_and_query() -> None:
    assert relative_address("https://qa.example.com/rooms?floor=2") == "/rooms?floor=2"
    assert relative_address("https://qa.example.com") == "/"
    assert relative_address("/rooms") == "/rooms"


def test_an_element_is_named_by_role_and_name_or_by_a_positional_selector() -> None:
    assert target_document(SEND) == {"role": "button", "name": "Send"}
    second = target_document(ElementRef(role="button", name="Send", index=1))
    assert second == {"selector": 'role=button[name="Send"] >> nth=1'}
    assert "selector" in target_document(ElementRef(role="textbox", name=""))


def test_each_action_becomes_the_steps_a_scenario_can_repeat() -> None:
    opened = step_documents(NavigateAction(kind="navigate", url="/"))
    assert [step["action"] for step in opened] == ["goto"]
    click = step_documents(ClickAction(kind="click", target=SEND))
    assert click[0]["target"] == {"role": "button", "name": "Send"}
    typed = step_documents(TypeAction(kind="type", target=SEND, text="hello", submit=True))
    assert [step["action"] for step in typed] == ["fill", "press"]
    assert typed[0]["value"] == "hello"
    assert typed[1]["value"] == "Enter"


def test_reading_and_finishing_leave_no_step() -> None:
    assert step_documents(ReadAction(kind="read")) == []
    assert step_documents(FinishAction(kind="finish")) == []


def test_the_document_is_a_recorded_flow_that_proves_nothing() -> None:
    document = scenario_document(
        "live-abc",
        "Live session: browse",
        "staff",
        "web",
        [LOGIN_STEP],
        [
            NavigateAction(kind="navigate", url="https://qa.example.com/rooms"),
            ReadAction(kind="read"),
            ClickAction(kind="click", target=SEND),
        ],
    )
    assert document["from_code"] is False
    assert document["proves"] == []
    assert [step["action"] for step in document["steps"]] == ["goto", "goto", "click"]
    assert document["steps"][1]["url"] == "/rooms"
    parsed = ScenarioDoc.model_validate(document)
    assert parsed.id == "live-abc"
    assert parsed.role == "staff"
    assert parsed.interface_id == "web"
    assert not parsed.synthetic
