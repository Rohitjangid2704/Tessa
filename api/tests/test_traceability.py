import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from tessa_api.db.models import ScenarioRow
from tessa_api.schemas.enums import ScenarioStatus, UserRole
from tessa_api.settings import Settings
from tests.intent_support import (
    CRITERION_ID,
    CRITERION_STATEMENT,
    add_criteria,
    criterion_entry,
    new_run_id,
    put_in_review,
    review,
    staff_chat_scenario,
)
from tests.stage_one import create_target
from tests.stage_two.support import OPEN_ISSUES, FakeTemporal, SeededTarget, seed_gracie
from tests.support import AuthHeaders, MakeUser, settings_with

pytestmark = pytest.mark.integration

COVERAGE_PATH = "/api/v1/coverage"
UNPROVEN_ID = "closed-issues-hidden"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(data_dir=tmp_path / "data")


@pytest.fixture
async def member_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def viewer_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.viewer))


@pytest.fixture
def temporal(db_app: FastAPI) -> FakeTemporal:
    fake = FakeTemporal()
    db_app.state.temporal = fake
    return fake


@pytest.fixture
async def seeded(
    client: httpx.AsyncClient, member_headers: dict[str, str], temporal: FakeTemporal
) -> SeededTarget:
    return await seed_gracie(client, member_headers)


def traceability_path(target_id: str) -> str:
    return f"/api/v1/targets/{target_id}/traceability"


async def retire_citing_scenario(app: FastAPI, scenario_id: uuid.UUID) -> uuid.UUID:
    async with app.state.session_factory() as session:
        other = await session.scalar(
            select(ScenarioRow)
            .where(ScenarioRow.feature_id == OPEN_ISSUES, ScenarioRow.id != scenario_id)
            .order_by(ScenarioRow.id)
            .limit(1)
        )
        assert other is not None
        other.parsed = {**other.parsed, "proves": [CRITERION_ID]}
        other.status = ScenarioStatus.retired
        await session.commit()
        return other.id


async def test_the_view_lists_each_criterion_with_its_scenarios_and_last_verdict(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    viewer_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await add_criteria(
        db_app,
        seeded.bundle_id,
        OPEN_ISSUES,
        [criterion_entry(), criterion_entry(UNPROVEN_ID, "Closed issues are never listed")],
    )
    run_id = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, run_id)
    await put_in_review(db_app, scenario_id, run_id, [CRITERION_ID], False)
    accepted = await review(client, member_headers, scenario_id, decision="accept")
    assert accepted.status_code == 200, accepted.text
    retired_id = await retire_citing_scenario(db_app, scenario_id)

    response = await client.get(traceability_path(seeded.target_id), headers=viewer_headers)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["target_id"] == seeded.target_id
    assert view["bundle_id"] == seeded.bundle_id
    assert [item["id"] for item in view["criteria"]] == [CRITERION_ID, UNPROVEN_ID]
    proven, unproven = view["criteria"]
    assert proven["feature_id"] == OPEN_ISSUES
    assert proven["statement"] == CRITERION_STATEMENT
    assert [item["scenario_id"] for item in proven["scenarios"]] == [str(scenario_id)]
    [scenario] = proven["scenarios"]
    assert scenario["status"] == "accepted"
    assert scenario["broken_requirement"] is False
    assert scenario["last_verdict"]["status"] == "pass"
    assert scenario["last_run_id"] == str(run_id)
    assert unproven["scenarios"] == []
    assert view["criteria_without_scenarios"] == [UNPROVEN_ID]
    without_criteria = {item["scenario_id"] for item in view["scenarios_without_criteria"]}
    assert without_criteria
    assert str(scenario_id) not in without_criteria
    assert str(retired_id) not in without_criteria


async def test_the_two_coverage_numbers_count_cells_of_the_baseline_plan(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await add_criteria(db_app, seeded.bundle_id, OPEN_ISSUES, [criterion_entry()])
    run_id = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, run_id)
    await put_in_review(db_app, scenario_id, run_id, [CRITERION_ID], False)
    accepted = await review(client, member_headers, scenario_id, decision="accept")
    assert accepted.status_code == 200, accepted.text
    coverage = await client.get(
        COVERAGE_PATH, params={"target_id": seeded.target_id}, headers=member_headers
    )
    assert coverage.status_code == 200, coverage.text
    covered_map = coverage.json()

    response = await client.get(traceability_path(seeded.target_id), headers=member_headers)
    assert response.status_code == 200, response.text
    numbers = response.json()["coverage"]
    assert numbers["cells_total"] == len(covered_map["cells"])
    assert numbers["cells_covered"] == covered_map["totals"]["covered"]
    assert 0 < numbers["cells_proving_criteria"] < numbers["cells_covered"]
    assert numbers["cells_proving_criteria"] == 1


async def test_a_target_without_a_valid_bundle_has_an_empty_view(
    client: httpx.AsyncClient, member_headers: dict[str, str]
) -> None:
    target = await create_target(client, member_headers, name="No bundle")
    response = await client.get(traceability_path(str(target["id"])), headers=member_headers)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "target_id": target["id"],
        "bundle_id": None,
        "criteria": [],
        "criteria_without_scenarios": [],
        "scenarios_without_criteria": [],
        "coverage": {"cells_total": 0, "cells_covered": 0, "cells_proving_criteria": 0},
    }


async def test_the_view_needs_a_token_and_a_known_target(
    client: httpx.AsyncClient, viewer_headers: dict[str, str]
) -> None:
    unknown = await client.get(traceability_path(str(uuid.uuid4())), headers=viewer_headers)
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"
    anonymous = await client.get(traceability_path(str(uuid.uuid4())))
    assert anonymous.status_code == 401
