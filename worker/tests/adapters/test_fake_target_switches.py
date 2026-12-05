from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import FastAPI

from tessa_demo.app import NEW_ROUTE_VARIABLE, RENAME_BUTTON_VARIABLE, create_app
from tessa_demo.dataset import STAFF_EMAIL, STAFF_PASSWORD

AVAILABILITY_PATH = "/qa/rooms/availability"
SEND_BUTTON_ID = 'id="send-message"'
RENAMED_BUTTON_ID = 'id="submit-message"'
DEMO_SCENARIO = (
    Path(__file__).resolve().parents[3]
    / "demo"
    / "bundle"
    / "tessa"
    / "scenarios"
    / "auth.login.staff"
    / "send-with-button-browser.yaml"
)


def client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fake.test")


async def chat_html(session: httpx.AsyncClient) -> str:
    login = await session.post(
        "/api/auth/login", json={"email": STAFF_EMAIL, "password": STAFF_PASSWORD}
    )
    assert login.status_code == 200
    page = await session.get("/chat")
    assert page.status_code == 200
    return page.text


@pytest.fixture(autouse=True)
def switches_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(RENAME_BUTTON_VARIABLE, raising=False)
    monkeypatch.delenv(NEW_ROUTE_VARIABLE, raising=False)


async def test_both_switches_are_off_by_default() -> None:
    app = create_app()
    async with client(app) as session:
        html = await chat_html(session)
        assert SEND_BUTTON_ID in html
        assert RENAMED_BUTTON_ID not in html
        assert (await session.get(AVAILABILITY_PATH)).status_code == 404
    assert AVAILABILITY_PATH not in app.openapi()["paths"]


async def test_the_rename_switch_gives_the_send_button_another_id_and_label() -> None:
    async with client(create_app(rename_button=True)) as session:
        html = await chat_html(session)
    assert RENAMED_BUTTON_ID in html
    assert ">Submit</button>" in html
    assert SEND_BUTTON_ID not in html
    assert 'data-testid="send"' in html


async def test_the_environment_variable_switches_the_rename_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(RENAME_BUTTON_VARIABLE, "1")
    async with client(create_app()) as session:
        assert RENAMED_BUTTON_ID in await chat_html(session)


@pytest.mark.parametrize("value", ["", "0", "no", "off"])
async def test_a_variable_that_is_not_on_leaves_the_button_alone(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv(RENAME_BUTTON_VARIABLE, value)
    async with client(create_app()) as session:
        assert SEND_BUTTON_ID in await chat_html(session)


async def test_the_new_route_switch_adds_the_availability_route_to_the_openapi_document() -> None:
    app = create_app(new_route=True)
    async with client(app) as session:
        response = await session.get(AVAILABILITY_PATH)
    assert response.status_code == 200
    clean = ["20001", "20004", "20006", "20007", "20008"]
    assert response.json() == {"available": len(clean), "rooms": clean}
    assert "get" in app.openapi()["paths"][AVAILABILITY_PATH]


async def test_the_environment_variable_switches_the_new_route_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(NEW_ROUTE_VARIABLE, "true")
    app = create_app()
    assert AVAILABILITY_PATH in app.openapi()["paths"]


def test_the_demo_scenario_keeps_the_old_selector_so_the_rename_breaks_it() -> None:
    scenario = yaml.safe_load(DEMO_SCENARIO.read_text(encoding="utf-8"))
    clicks = [step for step in scenario["steps"] if step["action"] == "click"]
    selectors = [step["target"].get("selector") for step in clicks]
    assert "#send-message" in selectors
    assert scenario["interface_id"] == "browser"
