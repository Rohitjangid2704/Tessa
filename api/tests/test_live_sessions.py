import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from temporalio.client import (
    WorkflowExecutionStatus,
    WorkflowQueryFailedError,
    WorkflowUpdateFailedError,
)
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from tessa_api.db.models import LiveSessionRow, LiveSessionStepRow
from tessa_api.schemas.enums import UserRole
from tessa_api.schemas.explore_actions import explore_action_adapter
from tessa_api.schemas.live_sessions import (
    LiveActionRequest,
    LiveClaimStatus,
    LiveFinishRequest,
    LiveSessionStatus,
)
from tessa_api.schemas.live_temporal import (
    LIVE_ACT_UPDATE,
    LIVE_CHECK_UPDATE,
    LIVE_FINISH_UPDATE,
    LIVE_SESSION_WORKFLOW,
    LIVE_TURN_UPDATE,
)
from tessa_api.services.live_sessions import (
    EXECUTION_MARGIN,
    OPEN_SESSIONS_PER_TARGET,
    OPEN_SESSIONS_PER_USER,
    TURN_SUMMARY_MAX_CHARS,
    action_summary,
    live_workflow_id,
    manifest_role_ids,
    parse_claim_status,
    parse_status,
    settled_status,
    turn_summary,
    without_query,
)
from tessa_api.settings import Settings
from tessa_api.temporal_client import temporal_unavailable
from tests.stage_one import create_target
from tests.stage_two.support import SeededTarget, seed_gracie, set_environment
from tests.support import AuthHeaders, MakeUser, settings_with

LIVE_PATH = "/api/v1/live-sessions"
ACT_URL = "http://localhost:8080/rooms"
GOAL = "Find a page that breaks"
PRODUCTION_URL = "https://shop.example.com"

OPEN = "open"
CLICK_SAVE = {"kind": "click", "target": {"role": "button", "name": "Save"}}

DEFAULT_REPLIES: dict[str, dict[str, Any]] = {
    LIVE_ACT_UPDATE: {
        "index": 1,
        "ok": True,
        "observation": "Rooms page",
        "url": ACT_URL,
        "error": None,
        "actions_left": 39,
        "console_errors": [],
    },
    LIVE_TURN_UPDATE: {
        "index": 1,
        "answer": "Two rooms need cleaning",
        "tools": [],
        "cards": [],
        "error": None,
    },
    LIVE_CHECK_UPDATE: {"results": [{"kind": "text", "ok": True}], "passed": True},
    LIVE_FINISH_UPDATE: {
        "status": "finished",
        "claim_status": "not_confirmed",
        "finding_id": None,
        "scenario_id": None,
        "reason": "replay did not reproduce the claim",
    },
}


def state_reply(
    status: str = OPEN, actions_used: int = 1, cost_usd: float = 0.02, url: str | None = ACT_URL
) -> dict[str, Any]:
    return {
        "status": status,
        "actions_used": actions_used,
        "cost_usd": cost_usd,
        "deadline_at": datetime.now(UTC).isoformat(),
        "last_url": url,
    }


@dataclass
class StartedSession:
    name: str
    argument: dict[str, Any]
    workflow_id: str
    execution_timeout: timedelta | None


@dataclass
class SentUpdate:
    workflow_id: str
    name: str
    argument: dict[str, Any]


class FakeLiveHandle:
    def __init__(self, fake: "FakeLiveTemporal", workflow_id: str) -> None:
        self.fake = fake
        self.workflow_id = workflow_id

    async def execute_update(
        self,
        name: str,
        arg: BaseModel,
        *,
        result_type: type[BaseModel],
        rpc_timeout: timedelta | None = None,
    ) -> BaseModel:
        self.fake.updates.append(SentUpdate(self.workflow_id, name, arg.model_dump(mode="json")))
        if self.fake.gone:
            raise RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b"")
        if self.fake.refuse:
            raise WorkflowUpdateFailedError(ApplicationError("the session is closed"))
        return result_type.model_validate(self.fake.replies[name])

    async def query(
        self, name: str, *, result_type: type[BaseModel], rpc_timeout: timedelta | None = None
    ) -> BaseModel:
        if self.fake.state is None:
            raise WorkflowQueryFailedError("no state")
        return result_type.model_validate(self.fake.state)

    async def describe(self, *, rpc_timeout: timedelta | None = None) -> SimpleNamespace:
        if self.fake.gone:
            raise RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b"")
        running = WorkflowExecutionStatus.RUNNING
        ended = WorkflowExecutionStatus.COMPLETED
        return SimpleNamespace(status=running if self.fake.running else ended)


class FakeLiveClient:
    def __init__(self, fake: "FakeLiveTemporal") -> None:
        self.fake = fake

    def get_workflow_handle(self, workflow_id: str) -> FakeLiveHandle:
        return FakeLiveHandle(self.fake, workflow_id)


class FakeLiveTemporal:
    def __init__(self) -> None:
        self.started: list[StartedSession] = []
        self.updates: list[SentUpdate] = []
        self.replies: dict[str, dict[str, Any]] = {
            name: dict(reply) for name, reply in DEFAULT_REPLIES.items()
        }
        self.state: dict[str, Any] | None = state_reply()
        self.start_failure: Exception | None = None
        self.gone = False
        self.refuse = False
        self.running = True

    async def ensure_available(self) -> None:
        return None

    async def start_workflow(
        self,
        name: str,
        argument: BaseModel,
        workflow_id: str,
        execution_timeout: timedelta | None = None,
    ) -> None:
        if self.start_failure is not None:
            raise self.start_failure
        self.started.append(
            StartedSession(name, argument.model_dump(mode="json"), workflow_id, execution_timeout)
        )

    async def connected_client(self) -> FakeLiveClient:
        return FakeLiveClient(self)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(data_dir=tmp_path / "data")


@pytest.fixture
async def member_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def admin_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.admin))


@pytest.fixture
async def viewer_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.viewer))


@pytest.fixture
def temporal(db_app: FastAPI) -> FakeLiveTemporal:
    fake = FakeLiveTemporal()
    db_app.state.temporal = fake
    return fake


@pytest.fixture
async def seeded(
    client: httpx.AsyncClient, member_headers: dict[str, str], temporal: FakeLiveTemporal
) -> SeededTarget:
    return await seed_gracie(client, member_headers)


async def open_session(
    client: httpx.AsyncClient, headers: dict[str, str], target_id: str, **overrides: Any
) -> httpx.Response:
    body = {"target_id": target_id, "role": "staff", "goal": GOAL, **overrides}
    return await client.post(LIVE_PATH, json=body, headers=headers)


async def opened(
    client: httpx.AsyncClient, headers: dict[str, str], target_id: str, **overrides: Any
) -> dict[str, Any]:
    response = await open_session(client, headers, target_id, **overrides)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def act(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    session_id: str,
    action: dict[str, Any] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{LIVE_PATH}/{session_id}/actions",
        json={"action": CLICK_SAVE if action is None else action},
        headers=headers,
    )


async def read_session(
    client: httpx.AsyncClient, headers: dict[str, str], session_id: str
) -> dict[str, Any]:
    response = await client.get(f"{LIVE_PATH}/{session_id}", headers=headers)
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    return detail


def error_of(response: httpx.Response) -> dict[str, Any]:
    error: dict[str, Any] = response.json()["error"]
    return error


def without_time(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in step.items() if key != "at"} for step in steps]


def parsed(moment: str) -> datetime:
    return datetime.fromisoformat(moment)


async def session_rows(app: FastAPI) -> list[LiveSessionRow]:
    async with app.state.session_factory() as session:
        return list((await session.scalars(select(LiveSessionRow))).all())


async def session_row(app: FastAPI, session_id: str) -> LiveSessionRow:
    async with app.state.session_factory() as session:
        row = await session.get(LiveSessionRow, uuid.UUID(session_id))
        assert row is not None
        return row


async def step_rows(app: FastAPI, session_id: str) -> list[LiveSessionStepRow]:
    async with app.state.session_factory() as session:
        statement = (
            select(LiveSessionStepRow)
            .where(LiveSessionStepRow.session_id == uuid.UUID(session_id))
            .order_by(LiveSessionStepRow.index)
        )
        return list((await session.scalars(statement)).all())


async def set_deadline(app: FastAPI, session_id: str, deadline: datetime) -> None:
    async with app.state.session_factory() as session:
        await session.execute(
            update(LiveSessionRow)
            .where(LiveSessionRow.id == uuid.UUID(session_id))
            .values(deadline_at=deadline)
        )
        await session.commit()


async def another_member(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.member))


@pytest.mark.parametrize(
    ("action", "summary"),
    [
        ({"kind": "navigate", "url": "http://localhost:8080/rooms?t=1#top"}, "navigate to "),
        (CLICK_SAVE, "click button 'Save'"),
        ({"kind": "click", "target": {"role": "link", "name": ""}}, "click link"),
        (
            {"kind": "type", "target": {"role": "textbox", "name": "Password"}, "text": "hunter2"},
            "type into textbox 'Password'",
        ),
        (
            {
                "kind": "type",
                "target": {"role": "textbox", "name": "Search"},
                "text": "dirty",
                "submit": True,
            },
            "type into textbox 'Search' and submit",
        ),
        ({"kind": "read"}, "read the page"),
        ({"kind": "read", "target": {"role": "heading", "name": "Rooms"}}, "read heading 'Rooms'"),
    ],
)
def test_an_action_summary_names_the_action_and_never_the_typed_text(
    action: dict[str, Any], summary: str
) -> None:
    text = action_summary(explore_action_adapter.validate_python(action))
    assert text.startswith(summary)
    assert "hunter2" not in text
    assert "dirty" not in text


def test_a_navigate_summary_drops_the_query_the_fragment_and_the_credentials() -> None:
    action = explore_action_adapter.validate_python(
        {"kind": "navigate", "url": "https://user:pw@example.test/a/b?token=abc#frag"}
    )
    assert action_summary(action) == "navigate to https://example.test/a/b"
    assert without_query("/rooms?floor=2") == "/rooms"


def test_a_turn_summary_collapses_blanks_and_is_clipped() -> None:
    assert turn_summary("  which\n rooms   are dirty? ") == "say: which rooms are dirty?"
    long_summary = turn_summary("word " * 200)
    assert long_summary.startswith("say: ")
    assert len(long_summary) == len("say: ") + TURN_SUMMARY_MAX_CHARS
    assert long_summary.endswith("...")


def test_the_workflow_id_is_built_from_the_session_id() -> None:
    session_id = uuid.uuid4()
    assert live_workflow_id(session_id) == f"live-session-{session_id}"


def test_manifest_role_ids_reads_the_role_ids_and_ignores_the_rest() -> None:
    manifest = {"roles": [{"id": "staff"}, {"id": "admin", "level": 3}, {"level": 1}, "oops"]}
    assert manifest_role_ids(manifest) == {"staff", "admin"}
    assert manifest_role_ids({"roles": "none"}) == frozenset()
    assert manifest_role_ids(None) == frozenset()


def test_statuses_that_are_unknown_or_open_fall_back_when_a_session_ends() -> None:
    assert parse_status("capped") is LiveSessionStatus.capped
    assert parse_status("exploded") is None
    assert settled_status("capped", LiveSessionStatus.finished) is LiveSessionStatus.capped
    assert settled_status("open", LiveSessionStatus.finished) is LiveSessionStatus.finished
    assert settled_status("exploded", LiveSessionStatus.failed) is LiveSessionStatus.failed
    assert parse_claim_status("confirmed") is LiveClaimStatus.confirmed
    assert parse_claim_status("maybe") is LiveClaimStatus.none


def test_a_finish_action_is_not_taken_on_the_action_route() -> None:
    with pytest.raises(ValidationError):
        LiveActionRequest.model_validate({"action": {"kind": "finish"}})
    assert LiveActionRequest.model_validate({"action": CLICK_SAVE}).action.kind == "click"


def test_a_finish_request_sends_a_claim_and_its_assertion_together() -> None:
    assertion = {"check": "text_contains", "value": "Error"}
    with pytest.raises(ValidationError):
        LiveFinishRequest.model_validate({"claim": "Save fails"})
    with pytest.raises(ValidationError):
        LiveFinishRequest.model_validate({"assertion": assertion})
    both = LiveFinishRequest.model_validate({"claim": "Save fails", "assertion": assertion})
    assert both.assertion is not None
    nothing = LiveFinishRequest.model_validate({})
    assert (nothing.claim, nothing.assertion, nothing.save_as_scenario) == (None, None, False)


@pytest.mark.integration
async def test_opening_a_session_stores_it_and_starts_the_workflow(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    session_id = created["id"]
    assert uuid.UUID(session_id).version == 7
    assert (created["target_id"], created["kind"], created["role"], created["goal"]) == (
        seeded.target_id,
        "browser",
        "staff",
        GOAL,
    )
    assert (created["status"], created["actions_used"], created["cost_usd"]) == (OPEN, 0, 0.0)
    limits = (created["max_actions"], created["max_minutes"], created["max_cost_usd"])
    assert limits == (40, 15, 0.5)
    assert (created["claim"], created["claim_status"]) == (None, "none")
    assert (created["finding_id"], created["scenario_id"], created["finished_at"]) == (
        None,
        None,
        None,
    )
    assert created["steps"] == []
    window = parsed(created["deadline_at"]) - parsed(created["created_at"])
    assert timedelta(minutes=14, seconds=50) < window < timedelta(minutes=15, seconds=10)
    row = await session_row(db_app, session_id)
    assert row.workflow_id == f"live-session-{session_id}"
    assert str(row.created_by) == created["created_by"]
    [started] = temporal.started
    assert (started.name, started.workflow_id) == (LIVE_SESSION_WORKFLOW, row.workflow_id)
    assert started.execution_timeout == timedelta(minutes=15) + EXECUTION_MARGIN
    expected = {
        "session_id": session_id,
        "target_id": seeded.target_id,
        "role": "staff",
        "goal": GOAL,
        "kind": "browser",
        "max_actions": 40,
        "max_minutes": 15,
        "max_cost_usd": 0.5,
        "requested_by": created["created_by"],
    }
    assert {key: started.argument[key] for key in expected} == expected


@pytest.mark.integration
async def test_the_limits_of_a_session_are_taken_from_the_request(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(
        client,
        member_headers,
        seeded.target_id,
        kind="chat",
        max_actions=5,
        max_minutes=2,
        max_cost_usd=0,
    )
    assert (created["kind"], created["max_actions"], created["max_minutes"]) == ("chat", 5, 2)
    assert created["max_cost_usd"] == 0
    assert temporal.started[0].execution_timeout == timedelta(minutes=2) + EXECUTION_MARGIN
    assert temporal.started[0].argument["kind"] == "chat"


@pytest.mark.integration
@pytest.mark.parametrize(
    "overrides",
    [
        {"max_actions": 101},
        {"max_actions": 0},
        {"max_minutes": 31},
        {"max_cost_usd": 5.1},
        {"max_cost_usd": -1},
        {"goal": ""},
        {"goal": "x" * 1001},
        {"role": ""},
        {"kind": "voice"},
    ],
)
async def test_a_request_outside_the_limits_is_refused_with_422(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
    overrides: dict[str, Any],
) -> None:
    response = await open_session(client, member_headers, seeded.target_id, **overrides)
    assert response.status_code == 422
    assert error_of(response)["code"] == "validation_failed"
    assert temporal.started == []
    assert await session_rows(db_app) == []


@pytest.mark.integration
async def test_a_viewer_cannot_open_a_session(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    response = await open_session(client, viewer_headers, seeded.target_id)
    assert response.status_code == 403
    assert temporal.started == []


@pytest.mark.integration
async def test_an_unknown_target_is_404(
    client: httpx.AsyncClient, member_headers: dict[str, str], temporal: FakeLiveTemporal
) -> None:
    response = await open_session(client, member_headers, str(uuid.uuid4()))
    assert response.status_code == 404


@pytest.mark.integration
async def test_a_production_target_is_refused_and_nothing_is_started(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    await set_environment(
        client, member_headers, seeded.target_id, {"GRACIE_BASE_URL": PRODUCTION_URL}
    )
    response = await open_session(client, member_headers, seeded.target_id)
    assert response.status_code == 409
    assert error_of(response)["code"] == "production_refused"
    assert temporal.started == []
    assert await session_rows(db_app) == []


@pytest.mark.integration
async def test_a_target_without_a_valid_bundle_is_not_ready(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
) -> None:
    target = await create_target(client, member_headers, name="Bare")
    response = await open_session(client, member_headers, str(target["id"]))
    assert response.status_code == 409
    assert error_of(response)["code"] == "target_not_ready"
    assert temporal.started == []
    assert await session_rows(db_app) == []


@pytest.mark.integration
async def test_a_role_that_is_not_in_the_manifest_is_not_ready(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    response = await open_session(client, member_headers, seeded.target_id, role="janitor")
    assert response.status_code == 409
    error = error_of(response)
    assert error["code"] == "target_not_ready"
    assert error["details"][0]["loc"] == ["body", "role"]
    assert temporal.started == []
    assert await session_rows(db_app) == []


@pytest.mark.integration
async def test_a_user_may_hold_only_two_open_sessions(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    for _ in range(OPEN_SESSIONS_PER_USER):
        await opened(client, member_headers, seeded.target_id)
    response = await open_session(client, member_headers, seeded.target_id)
    assert response.status_code == 409
    assert error_of(response)["code"] == "too_many_sessions"
    assert len(temporal.started) == OPEN_SESSIONS_PER_USER
    assert len(await session_rows(db_app)) == OPEN_SESSIONS_PER_USER


@pytest.mark.integration
async def test_a_session_that_ended_frees_a_place(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    first = await opened(client, member_headers, seeded.target_id)
    await opened(client, member_headers, seeded.target_id)
    finished = await client.post(
        f"{LIVE_PATH}/{first['id']}/finish", json={}, headers=member_headers
    )
    assert finished.status_code == 200, finished.text
    assert (await open_session(client, member_headers, seeded.target_id)).status_code == 201


@pytest.mark.integration
async def test_a_target_may_hold_only_five_open_sessions(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    make_user: MakeUser,
    auth_headers: AuthHeaders,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    owners = [member_headers]
    for _ in range(2):
        owners.append(await another_member(make_user, auth_headers))
    opened_count = 0
    for headers in owners:
        for _ in range(OPEN_SESSIONS_PER_USER):
            if opened_count == OPEN_SESSIONS_PER_TARGET:
                break
            await opened(client, headers, seeded.target_id)
            opened_count += 1
    late_comer = await another_member(make_user, auth_headers)
    response = await open_session(client, late_comer, seeded.target_id)
    assert response.status_code == 409
    assert error_of(response)["code"] == "too_many_sessions"
    assert len(temporal.started) == OPEN_SESSIONS_PER_TARGET


@pytest.mark.integration
async def test_a_workflow_that_cannot_be_started_leaves_a_failed_session(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    temporal.start_failure = temporal_unavailable("test double is down")
    response = await open_session(client, member_headers, seeded.target_id)
    assert response.status_code == 503
    [row] = await session_rows(db_app)
    assert row.status is LiveSessionStatus.failed
    assert row.finished_at is not None


@pytest.mark.integration
async def test_an_action_is_sent_as_an_update_and_recorded_as_a_step(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    session_id = created["id"]
    temporal.state = state_reply(actions_used=1, cost_usd=0.02)
    response = await act(client, member_headers, session_id)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "index": 1,
        "ok": True,
        "observation": "Rooms page",
        "url": ACT_URL,
        "error": None,
        "actions_left": 39,
        "console_errors": [],
    }
    [sent] = temporal.updates
    assert (sent.workflow_id, sent.name) == (f"live-session-{session_id}", LIVE_ACT_UPDATE)
    assert sent.argument["action"]["kind"] == "click"
    assert sent.argument["action"]["target"]["name"] == "Save"
    detail = await read_session(client, member_headers, session_id)
    assert (detail["status"], detail["actions_used"], detail["last_url"]) == (OPEN, 1, ACT_URL)
    assert detail["cost_usd"] == pytest.approx(0.02)
    assert without_time(detail["steps"]) == [
        {"index": 1, "kind": "action", "summary": "click button 'Save'", "ok": True, "url": ACT_URL}
    ]
    [step] = await step_rows(db_app, session_id)
    assert (step.index, step.ok) == (1, True)


@pytest.mark.integration
async def test_the_counts_come_from_the_reply_when_the_state_query_fails(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, max_actions=10)
    temporal.state = None
    temporal.replies[LIVE_ACT_UPDATE]["actions_left"] = 7
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 200, response.text
    detail = await read_session(client, member_headers, created["id"])
    assert (detail["actions_used"], detail["last_url"], detail["status"]) == (3, ACT_URL, OPEN)


@pytest.mark.integration
async def test_a_failed_action_is_a_step_that_is_not_ok(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    temporal.replies[LIVE_ACT_UPDATE].update(ok=False, error="element not found", observation="")
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 200, response.text
    assert (response.json()["ok"], response.json()["error"]) == (False, "element not found")
    detail = await read_session(client, member_headers, created["id"])
    assert [step["ok"] for step in detail["steps"]] == [False]


@pytest.mark.integration
async def test_typed_text_never_reaches_the_stored_steps(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    action = {"kind": "type", "target": {"role": "textbox", "name": "Note"}, "text": "hunter2"}
    response = await act(client, member_headers, created["id"], action)
    assert response.status_code == 200, response.text
    assert temporal.updates[0].argument["action"]["text"] == "hunter2"
    detail = await read_session(client, member_headers, created["id"])
    assert detail["steps"][0]["summary"] == "type into textbox 'Note'"
    assert "hunter2" not in str(detail)


@pytest.mark.integration
async def test_a_finish_action_on_the_action_route_is_422(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    response = await act(client, member_headers, created["id"], {"kind": "finish"})
    assert response.status_code == 422
    assert temporal.updates == []


@pytest.mark.integration
async def test_actions_and_turns_must_fit_the_kind_of_the_session(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    chat = await opened(client, member_headers, seeded.target_id, kind="chat")
    browser = await opened(client, member_headers, seeded.target_id)
    wrong_action = await act(client, member_headers, chat["id"])
    wrong_turn = await client.post(
        f"{LIVE_PATH}/{browser['id']}/turns", json={"message": "hello"}, headers=member_headers
    )
    for response in (wrong_action, wrong_turn):
        assert response.status_code == 409
        assert error_of(response)["code"] == "session_kind_mismatch"
    assert temporal.updates == []


@pytest.mark.integration
async def test_a_turn_is_sent_and_recorded_as_a_step(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, kind="chat")
    temporal.state = state_reply(actions_used=0, cost_usd=0.04, url=None)
    response = await client.post(
        f"{LIVE_PATH}/{created['id']}/turns",
        json={"message": "Which rooms are dirty?"},
        headers=member_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "index": 1,
        "answer": "Two rooms need cleaning",
        "tools": [],
        "cards": [],
        "error": None,
    }
    [sent] = temporal.updates
    assert (sent.name, sent.argument["message"]) == (LIVE_TURN_UPDATE, "Which rooms are dirty?")
    detail = await read_session(client, member_headers, created["id"])
    assert detail["cost_usd"] == pytest.approx(0.04)
    assert without_time(detail["steps"]) == [
        {
            "index": 1,
            "kind": "turn",
            "summary": "say: Which rooms are dirty?",
            "ok": True,
            "url": None,
        }
    ]


@pytest.mark.integration
async def test_a_message_outside_the_limits_is_422(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, kind="chat")
    for message in ("", "x" * 2001):
        response = await client.post(
            f"{LIVE_PATH}/{created['id']}/turns", json={"message": message}, headers=member_headers
        )
        assert response.status_code == 422


@pytest.mark.integration
async def test_a_check_returns_the_results_and_adds_no_step(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, kind="chat")
    temporal.state = state_reply(actions_used=0, cost_usd=0.07, url=None)
    criteria = [{"kind": "text", "contains": "two rooms"}]
    response = await client.post(
        f"{LIVE_PATH}/{created['id']}/check", json={"criteria": criteria}, headers=member_headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"results": [{"kind": "text", "ok": True}], "passed": True}
    [sent] = temporal.updates
    assert (sent.name, sent.argument["criteria"]) == (LIVE_CHECK_UPDATE, criteria)
    detail = await read_session(client, member_headers, created["id"])
    assert detail["steps"] == []
    assert detail["cost_usd"] == pytest.approx(0.07)


@pytest.mark.integration
async def test_a_check_without_criteria_is_422(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, kind="chat")
    response = await client.post(
        f"{LIVE_PATH}/{created['id']}/check", json={"criteria": []}, headers=member_headers
    )
    assert response.status_code == 422


@pytest.mark.integration
async def test_finishing_stores_the_claim_and_closes_the_session(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    session_id = created["id"]
    await act(client, member_headers, session_id)
    temporal.state = state_reply("finished", actions_used=1, cost_usd=0.03)
    body = {
        "claim": "Save fails with an error",
        "assertion": {"check": "text_contains", "value": "Error"},
        "save_as_scenario": True,
        "scenario_title": "Saving a room fails",
    }
    response = await client.post(
        f"{LIVE_PATH}/{session_id}/finish", json=body, headers=member_headers
    )
    assert response.status_code == 200, response.text
    final = response.json()
    assert final["id"] == session_id
    assert (final["status"], final["claim"], final["claim_status"]) == (
        "finished",
        "Save fails with an error",
        "not_confirmed",
    )
    assert (final["finding_id"], final["scenario_id"]) == (None, None)
    assert final["finished_at"] is not None
    assert final["cost_usd"] == pytest.approx(0.03)
    assert [step["index"] for step in final["steps"]] == [1]
    sent = temporal.updates[-1]
    assert sent.name == LIVE_FINISH_UPDATE
    assert sent.argument["claim"] == "Save fails with an error"
    assert sent.argument["assertion"] == {"check": "text_contains", "value": "Error"}
    assert (sent.argument["save_as_scenario"], sent.argument["scenario_title"]) == (
        True,
        "Saving a room fails",
    )
    row = await session_row(db_app, session_id)
    assert row.status is LiveSessionStatus.finished
    assert row.claim_status is LiveClaimStatus.not_confirmed
    again = await act(client, member_headers, session_id)
    assert again.status_code == 409
    assert error_of(again)["code"] == "session_not_open"
    finished_twice = await client.post(
        f"{LIVE_PATH}/{session_id}/finish", json={}, headers=member_headers
    )
    assert finished_twice.status_code == 409
    assert error_of(finished_twice)["code"] == "session_not_open"


@pytest.mark.integration
async def test_finishing_without_a_claim_ends_with_no_claim(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    temporal.replies[LIVE_FINISH_UPDATE].update(claim_status="none", reason="nothing found")
    response = await client.post(
        f"{LIVE_PATH}/{created['id']}/finish", json={}, headers=member_headers
    )
    assert response.status_code == 200, response.text
    final = response.json()
    assert (final["status"], final["claim"], final["claim_status"]) == ("finished", None, "none")


@pytest.mark.integration
async def test_a_claim_without_an_assertion_is_422(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    response = await client.post(
        f"{LIVE_PATH}/{created['id']}/finish", json={"claim": "It breaks"}, headers=member_headers
    )
    assert response.status_code == 422
    assert temporal.updates == []


@pytest.mark.integration
async def test_a_session_that_ended_by_a_cap_is_stored_as_capped(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, max_actions=1)
    temporal.replies[LIVE_ACT_UPDATE]["actions_left"] = 0
    temporal.state = state_reply("capped", actions_used=1)
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 200, response.text
    assert response.json()["actions_left"] == 0
    row = await session_row(db_app, created["id"])
    assert row.status is LiveSessionStatus.capped
    assert row.finished_at is not None
    later = await act(client, member_headers, created["id"])
    assert later.status_code == 409
    assert error_of(later)["code"] == "session_not_open"


@pytest.mark.integration
async def test_a_refused_update_mirrors_the_state_and_answers_409(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    temporal.refuse = True
    temporal.state = state_reply("capped", actions_used=40, cost_usd=0.0)
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 409
    assert error_of(response)["code"] == "session_not_open"
    row = await session_row(db_app, created["id"])
    assert (row.status, row.actions_used) == (LiveSessionStatus.capped, 40)
    assert await step_rows(db_app, created["id"]) == []


@pytest.mark.integration
async def test_a_refused_update_of_an_open_session_is_a_plain_conflict(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    temporal.refuse = True
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 409
    assert error_of(response)["code"] == "conflict"
    assert (await session_row(db_app, created["id"])).status is LiveSessionStatus.open


@pytest.mark.integration
async def test_a_workflow_that_is_gone_is_502_and_the_session_is_marked_failed(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    temporal.gone = True
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 502
    assert error_of(response)["code"] == "session_unavailable"
    row = await session_row(db_app, created["id"])
    assert row.status is LiveSessionStatus.failed
    assert row.finished_at is not None
    detail = await read_session(client, member_headers, created["id"])
    assert detail["status"] == "failed"
    again = await act(client, member_headers, created["id"])
    assert again.status_code == 409
    assert error_of(again)["code"] == "session_not_open"


@pytest.mark.integration
async def test_only_the_owner_or_an_admin_may_use_a_session(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    admin_headers: dict[str, str],
    viewer_headers: dict[str, str],
    make_user: MakeUser,
    auth_headers: AuthHeaders,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    stranger = await another_member(make_user, auth_headers)
    denied = await act(client, stranger, created["id"])
    assert denied.status_code == 403
    assert (await act(client, viewer_headers, created["id"])).status_code == 403
    assert temporal.updates == []
    allowed = await act(client, admin_headers, created["id"])
    assert allowed.status_code == 200, allowed.text
    for headers in (stranger, viewer_headers):
        detail = await read_session(client, headers, created["id"])
        assert detail["id"] == created["id"]


@pytest.mark.integration
async def test_a_stranger_cannot_finish_or_check_a_session(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    make_user: MakeUser,
    auth_headers: AuthHeaders,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id, kind="chat")
    stranger = await another_member(make_user, auth_headers)
    for path, body in (
        ("finish", {}),
        ("check", {"criteria": [{"kind": "text"}]}),
        ("turns", {"message": "hi"}),
    ):
        response = await client.post(
            f"{LIVE_PATH}/{created['id']}/{path}", json=body, headers=stranger
        )
        assert response.status_code == 403, path
    assert temporal.updates == []


@pytest.mark.integration
async def test_an_unknown_session_is_404_on_every_route(
    client: httpx.AsyncClient, member_headers: dict[str, str], temporal: FakeLiveTemporal
) -> None:
    unknown = str(uuid.uuid4())
    assert (await client.get(f"{LIVE_PATH}/{unknown}", headers=member_headers)).status_code == 404
    assert (await act(client, member_headers, unknown)).status_code == 404
    for path, body in (
        ("turns", {"message": "hi"}),
        ("check", {"criteria": [{"kind": "text"}]}),
        ("finish", {}),
    ):
        response = await client.post(
            f"{LIVE_PATH}/{unknown}/{path}", json=body, headers=member_headers
        )
        assert response.status_code == 404, path


@pytest.mark.integration
async def test_an_overdue_session_whose_workflow_is_still_running_stays_open(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    await set_deadline(db_app, created["id"], datetime.now(UTC) - timedelta(minutes=1))
    temporal.running = True
    detail = await read_session(client, member_headers, created["id"])
    assert detail["status"] == OPEN
    assert detail["finished_at"] is None


@pytest.mark.integration
async def test_an_overdue_session_whose_workflow_ended_is_marked_expired_on_read(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    await set_deadline(db_app, created["id"], datetime.now(UTC) - timedelta(minutes=1))
    temporal.running = False
    temporal.state = None
    detail = await read_session(client, member_headers, created["id"])
    assert detail["status"] == "expired"
    assert detail["finished_at"] is not None
    row = await session_row(db_app, created["id"])
    assert row.status is LiveSessionStatus.expired


@pytest.mark.integration
async def test_an_overdue_session_takes_the_final_status_of_its_workflow(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    await set_deadline(db_app, created["id"], datetime.now(UTC) - timedelta(minutes=1))
    temporal.running = False
    temporal.state = state_reply("capped", actions_used=40, cost_usd=0.5)
    detail = await read_session(client, member_headers, created["id"])
    assert (detail["status"], detail["actions_used"]) == ("capped", 40)
    assert detail["cost_usd"] == pytest.approx(0.5)


@pytest.mark.integration
async def test_an_action_on_an_overdue_session_with_an_ended_workflow_is_409(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    await set_deadline(db_app, created["id"], datetime.now(UTC) - timedelta(minutes=1))
    temporal.running = False
    temporal.state = None
    response = await act(client, member_headers, created["id"])
    assert response.status_code == 409
    assert error_of(response)["code"] == "session_not_open"
    assert temporal.updates == []


@pytest.mark.integration
async def test_the_list_filters_by_target_and_status_and_leaves_out_the_steps(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    viewer_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    other_target = await seed_gracie(client, member_headers, name="Other")
    first = await opened(client, member_headers, seeded.target_id)
    second = await opened(client, member_headers, seeded.target_id)
    await act(client, member_headers, first["id"])
    finished = await client.post(
        f"{LIVE_PATH}/{second['id']}/finish", json={}, headers=member_headers
    )
    assert finished.status_code == 200, finished.text
    third = await opened(client, member_headers, other_target.target_id)

    everything = await client.get(
        LIVE_PATH, params={"include_total": "true"}, headers=viewer_headers
    )
    assert everything.status_code == 200, everything.text
    page = everything.json()
    assert page["total"] == 3
    assert [item["id"] for item in page["items"]] == [third["id"], second["id"], first["id"]]
    assert all(item["steps"] == [] for item in page["items"])

    of_target = await client.get(
        LIVE_PATH, params={"target_id": seeded.target_id}, headers=viewer_headers
    )
    assert [item["id"] for item in of_target.json()["items"]] == [second["id"], first["id"]]

    open_ones = await client.get(
        LIVE_PATH,
        params={"target_id": seeded.target_id, "status": "open"},
        headers=viewer_headers,
    )
    assert [item["id"] for item in open_ones.json()["items"]] == [first["id"]]

    two_statuses = await client.get(
        LIVE_PATH, params=[("status", "open"), ("status", "finished")], headers=viewer_headers
    )
    assert len(two_statuses.json()["items"]) == 3

    detail = await read_session(client, viewer_headers, first["id"])
    assert len(detail["steps"]) == 1


@pytest.mark.integration
async def test_the_list_pages_with_a_cursor(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    viewer_headers: dict[str, str],
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    ids = [(await opened(client, member_headers, seeded.target_id))["id"] for _ in range(2)]
    first_page = await client.get(LIVE_PATH, params={"limit": 1}, headers=viewer_headers)
    body = first_page.json()
    assert [item["id"] for item in body["items"]] == [ids[1]]
    assert body["next_cursor"] is not None
    second_page = await client.get(
        LIVE_PATH, params={"limit": 1, "cursor": body["next_cursor"]}, headers=viewer_headers
    )
    assert [item["id"] for item in second_page.json()["items"]] == [ids[0]]
    assert second_page.json()["next_cursor"] is None


@pytest.mark.integration
async def test_deleting_a_session_deletes_its_steps(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeLiveTemporal,
    seeded: SeededTarget,
) -> None:
    created = await opened(client, member_headers, seeded.target_id)
    await act(client, member_headers, created["id"])
    assert len(await step_rows(db_app, created["id"])) == 1
    async with db_app.state.session_factory() as session:
        row = await session.get(LiveSessionRow, uuid.UUID(created["id"]))
        assert row is not None
        await session.delete(row)
        await session.commit()
    assert await step_rows(db_app, created["id"]) == []
