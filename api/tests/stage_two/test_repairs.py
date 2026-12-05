import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

from tessa_api.db.models import RunRow, RunScenarioRow, ScenarioRow, StepRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import (
    AdapterKind,
    RunScenarioStatus,
    RunStatus,
    ScenarioStatus,
)
from tests.stage_two.run_support import scenario_for, start_run, verdict
from tests.stage_two.support import CREATE_ISSUE, FakeTemporal, SeededTarget, seed_gracie

pytestmark = pytest.mark.integration

MISSING_TARGET = "selector=#book-room"
PAGE_URL = "http://localhost:8080/rooms"


def candidates_path(target_id: str) -> str:
    return f"/api/v1/targets/{target_id}/repair-candidates"


def repair_path(scenario_id: uuid.UUID) -> str:
    return f"/api/v1/scenarios/{scenario_id}/repair"


async def seed_failed_run(
    app: FastAPI,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    seeded: SeededTarget,
    failure_code: str | None = "element_missing",
    key: str = "repair-run-0001",
) -> dict[str, Any]:
    handle = await start_run(client, headers, seeded, key=key)
    run_id = uuid.UUID(handle["run_id"])
    async with app.state.session_factory() as session:
        run = await session.get(RunRow, run_id)
        assert run is not None
        assert run.plan_id is not None
        plan_id = run.plan_id
    scenario_id, _ = await scenario_for(app, plan_id, CREATE_ISSUE, "staff", "browser")
    now = datetime.now(UTC)
    run_scenario_id = new_id()
    step_id = new_id()
    async with app.state.session_factory() as session:
        scenario = await session.get(ScenarioRow, scenario_id)
        assert scenario is not None
        scenario.status = ScenarioStatus.accepted
        session.add(
            RunScenarioRow(
                id=run_scenario_id,
                run_id=run_id,
                scenario_id=scenario_id,
                scenario_version=scenario.version,
                role="staff",
                interface_id="browser",
                attempts_total=1,
                status=RunScenarioStatus.finished,
                verdict=verdict("fail", "step_not_completed"),
                attempts=[{"attempt": 0, "status": "finished", "verdict": verdict("fail")}],
                started_at=now,
                finished_at=now,
            )
        )
        await session.flush()
        response: dict[str, Any] = {
            "kind": "browser",
            "url": PAGE_URL,
            "title": "Rooms",
            "text_excerpt": None,
            "console": [],
            "dom_state": None,
        }
        if failure_code is not None:
            response.update(failure_code=failure_code, failed_target=MISSING_TARGET)
        session.add(
            StepRow(
                id=step_id,
                run_scenario_id=run_scenario_id,
                run_id=run_id,
                attempt=0,
                index=2,
                adapter=AdapterKind.browser,
                label="click selector=#book-room",
                request={
                    "kind": "browser",
                    "action": "click",
                    "target": MISSING_TARGET,
                    "text": None,
                    "url": None,
                },
                response=response,
                tier0={
                    "passed": False,
                    "failures": [
                        {
                            "check": "status",
                            "message": "the step did not complete: Timeout 15000ms exceeded.",
                            "expected": "a completed step",
                            "actual": "Timeout 15000ms exceeded.",
                        }
                    ],
                },
                latency_ms=15000,
                ok=False,
                started_at=now,
                finished_at=now,
            )
        )
        await session.execute(
            update(RunRow)
            .where(RunRow.id == run_id)
            .values(
                status=RunStatus.completed,
                started_at=now - timedelta(seconds=30),
                finished_at=now - timedelta(seconds=20),
            )
        )
        await session.commit()
    return {"scenario_id": scenario_id, "run_id": run_id, "step_id": step_id}


async def bump_version(app: FastAPI, scenario_id: uuid.UUID, status: ScenarioStatus) -> None:
    async with app.state.session_factory() as session:
        scenario = await session.get(ScenarioRow, scenario_id)
        assert scenario is not None
        scenario.version += 1
        scenario.status = status
        await session.commit()


async def test_a_target_with_no_failed_run_has_no_candidates(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    response = await client.get(candidates_path(seeded.target_id), headers=member_headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "runs_considered": 0}


async def test_a_scenario_that_failed_on_a_missing_element_is_a_candidate(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded)
    response = await client.get(candidates_path(seeded.target_id), headers=viewer_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["runs_considered"] == 1
    [item] = body["items"]
    assert item["scenario_id"] == str(seeded_run["scenario_id"])
    assert item["run_id"] == str(seeded_run["run_id"])
    assert item["step_id"] == str(seeded_run["step_id"])
    assert item["step_index"] == 2
    assert item["attempt"] == 0
    assert item["failure_code"] == "element_missing"
    assert item["selector"] == MISSING_TARGET
    assert item["page_url"] == PAGE_URL
    assert item["reason"] == "the step did not complete: Timeout 15000ms exceeded."
    assert item["last_passing_run_id"] is None
    assert item["version"] == 1
    assert item["age_seconds"] >= 20
    assert CREATE_ISSUE in item["feature_ids"]


@pytest.mark.parametrize("failure_code", ["other", "element_not_visible", None])
async def test_a_failure_that_is_not_a_missing_element_is_never_a_candidate(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
    failure_code: str | None,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    await seed_failed_run(db_app, client, member_headers, seeded, failure_code)
    response = await client.get(candidates_path(seeded.target_id), headers=member_headers)
    assert response.json()["items"] == []


async def test_a_scenario_that_changed_since_the_failed_run_is_not_a_candidate(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded)
    await bump_version(db_app, seeded_run["scenario_id"], ScenarioStatus.accepted)
    response = await client.get(candidates_path(seeded.target_id), headers=member_headers)
    assert response.json()["items"] == []


async def test_a_repair_is_linked_to_the_new_version_and_leaves_the_candidate_list(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded)
    scenario_id = seeded_run["scenario_id"]
    body = {"run_id": str(seeded_run["run_id"]), "step_index": 2}

    early = await client.post(repair_path(scenario_id), json=body, headers=member_headers)
    assert early.status_code == 409
    assert early.json()["error"]["details"][0]["code"] == "no_pending_version"

    await bump_version(db_app, scenario_id, ScenarioStatus.in_review)
    linked = await client.post(repair_path(scenario_id), json=body, headers=member_headers)
    assert linked.status_code == 200, linked.text
    assert linked.json()["status"] == "in_review"
    assert linked.json()["version"] == 2
    assert linked.json()["repaired_from"] == {
        "scenario_id": str(scenario_id),
        "version": 1,
        "run_id": str(seeded_run["run_id"]),
        "step_index": 2,
        "selector": MISSING_TARGET,
        "failure_code": "element_missing",
        "reason": "the step did not complete: Timeout 15000ms exceeded.",
    }

    stored = await client.get(f"/api/v1/scenarios/{scenario_id}", headers=member_headers)
    assert stored.json()["status"] == "in_review"
    assert stored.json()["provenance"]["repaired_from"]["selector"] == MISSING_TARGET

    listed = await client.get(candidates_path(seeded.target_id), headers=member_headers)
    assert listed.json()["items"] == []


async def test_a_repair_is_refused_for_a_failure_that_is_not_a_missing_element(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded, "other")
    await bump_version(db_app, seeded_run["scenario_id"], ScenarioStatus.in_review)
    refused = await client.post(
        repair_path(seeded_run["scenario_id"]),
        json={"run_id": str(seeded_run["run_id"]), "step_index": 2},
        headers=member_headers,
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["details"][0]["code"] == "not_element_missing"
    again = await client.post(
        repair_path(seeded_run["scenario_id"]),
        json={"run_id": str(seeded_run["run_id"]), "step_index": 0},
        headers=member_headers,
    )
    assert again.status_code == 422
    assert again.json()["error"]["details"][0]["code"] == "not_a_failed_step"


async def test_a_repair_is_refused_for_a_run_of_another_target(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    first = await seed_gracie(client, member_headers)
    second = await seed_gracie(client, member_headers, name="Second")
    first_run = await seed_failed_run(db_app, client, member_headers, first, key="repair-a-0001")
    second_run = await seed_failed_run(db_app, client, member_headers, second, key="repair-b-0001")
    await bump_version(db_app, first_run["scenario_id"], ScenarioStatus.in_review)
    refused = await client.post(
        repair_path(first_run["scenario_id"]),
        json={"run_id": str(second_run["run_id"]), "step_index": 2},
        headers=member_headers,
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["details"][0]["code"] == "run_not_of_target"


async def test_a_repair_is_refused_while_the_scenario_is_still_the_failed_version(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded)
    async with db_app.state.session_factory() as session:
        await session.execute(
            update(ScenarioRow)
            .where(ScenarioRow.id == seeded_run["scenario_id"])
            .values(status=ScenarioStatus.in_review)
        )
        await session.commit()
    refused = await client.post(
        repair_path(seeded_run["scenario_id"]),
        json={"run_id": str(seeded_run["run_id"]), "step_index": 2},
        headers=member_headers,
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["details"][0]["code"] == "not_a_new_version"


async def test_a_viewer_can_list_candidates_but_not_link_a_repair(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    seeded_run = await seed_failed_run(db_app, client, member_headers, seeded)
    listed = await client.get(candidates_path(seeded.target_id), headers=viewer_headers)
    assert listed.status_code == 200
    denied = await client.post(
        repair_path(seeded_run["scenario_id"]),
        json={"run_id": str(seeded_run["run_id"]), "step_index": 2},
        headers=viewer_headers,
    )
    assert denied.status_code == 403
