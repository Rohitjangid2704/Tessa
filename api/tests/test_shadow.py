import uuid

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import RunRow, RunScenarioRow, ScenarioRow
from tessa_api.db.models import Target as TargetRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import (
    RunKind,
    RunScenarioStatus,
    RunStatus,
    RunTrigger,
    UserRole,
    VerdictStatus,
)
from tessa_api.services.shadow import (
    is_shadowed,
    record_attempt_outcomes,
    shadowed_scenario_ids,
    target_in_shadow,
)
from tests.intent_support import read_scenario
from tests.stage_one import TARGETS_PATH
from tests.streams.run_rows import World, create_world
from tests.support import AuthHeaders, MakeUser

pytestmark = pytest.mark.integration

REQUIRED = 3
PASS = VerdictStatus.pass_


@pytest.fixture
async def member_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def admin_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.admin))


@pytest.fixture
async def world(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
) -> World:
    member = await make_user(UserRole.member)
    return await create_world(db_app, client, member, auth_headers(member))


async def finish_run(
    world: World,
    *verdicts: VerdictStatus,
    kind: RunKind = RunKind.suite,
    status: RunStatus = RunStatus.completed,
) -> uuid.UUID:
    run = RunRow(
        id=new_id(),
        kind=kind,
        target_id=world.target_id,
        bundle_id=world.bundle_id,
        status=status,
        trigger=RunTrigger.manual,
        config_snapshot={},
        budget={"max_usd": 5.0, "max_minutes": 30},
        counters={},
        workflow_id=f"execute-run-{new_id()}",
        created_by=world.user_id,
    )
    async with world.app.state.session_factory() as session:
        session.add(run)
        await session.flush()
        session.add_all(
            RunScenarioRow(
                id=new_id(),
                run_id=run.id,
                scenario_id=world.scenario_id,
                scenario_version=1,
                role="staff",
                interface_id=f"interface-{index}",
                attempts_total=1,
                status=RunScenarioStatus.finished,
                verdict={"status": verdict.value},
            )
            for index, verdict in enumerate(verdicts)
        )
        await session.commit()
    return run.id


async def record(world: World, run_id: uuid.UUID) -> list[uuid.UUID]:
    async with world.app.state.session_factory() as session:
        graduated = await record_attempt_outcomes(session, run_id, REQUIRED)
        await session.commit()
    return graduated


async def scenario_state(world: World) -> tuple[bool, int]:
    async with world.app.state.session_factory() as session:
        row = await session.get(ScenarioRow, world.scenario_id)
        assert row is not None
        return row.in_shadow, row.shadow_passes


async def target_state(world: World) -> tuple[bool, int]:
    async with world.app.state.session_factory() as session:
        row = await session.get(TargetRow, world.target_id)
        assert row is not None
        return row.in_shadow, row.shadow_passes


async def put_target_in_shadow(
    client: httpx.AsyncClient, headers: dict[str, str], world: World
) -> None:
    response = await client.patch(
        f"{TARGETS_PATH}/{world.target_id}", json={"in_shadow": True}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["in_shadow"] is True


def test_a_flag_is_the_shadow_answer() -> None:
    assert is_shadowed(True) is True
    assert is_shadowed(False) is False


async def test_a_new_scenario_and_a_new_target_start_as_the_policy_says(
    client: httpx.AsyncClient, member_headers: dict[str, str], world: World
) -> None:
    scenario = await read_scenario(client, member_headers, world.scenario_id)
    assert scenario["in_shadow"] is True
    assert scenario["shadow_passes"] == 0
    target = await client.get(f"{TARGETS_PATH}/{world.target_id}", headers=member_headers)
    assert target.json()["in_shadow"] is False


async def test_a_scenario_leaves_shadow_after_passes_in_a_row(world: World) -> None:
    assert await record(world, await finish_run(world, PASS)) == []
    assert await scenario_state(world) == (True, 1)
    assert await record(world, await finish_run(world, PASS)) == []
    assert await scenario_state(world) == (True, 2)
    graduated = await record(world, await finish_run(world, PASS))
    assert graduated == [world.scenario_id]
    assert await scenario_state(world) == (False, REQUIRED)


@pytest.mark.parametrize(
    "spoiling", [VerdictStatus.fail, VerdictStatus.flaky, VerdictStatus.uncertain]
)
async def test_anything_but_a_pass_starts_the_count_again(
    world: World, spoiling: VerdictStatus
) -> None:
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, spoiling))
    assert await scenario_state(world) == (True, 0)


async def test_a_skipped_scenario_keeps_its_count(world: World) -> None:
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, VerdictStatus.skipped))
    assert await scenario_state(world) == (True, 1)


async def test_one_failing_cell_spoils_the_run_and_passing_cells_count_once(
    world: World,
) -> None:
    await record(world, await finish_run(world, PASS, PASS))
    assert await scenario_state(world) == (True, 1)
    await record(world, await finish_run(world, PASS, VerdictStatus.fail))
    assert await scenario_state(world) == (True, 0)


async def test_recording_the_same_run_twice_counts_it_once(world: World) -> None:
    run_id = await finish_run(world, PASS)
    await record(world, run_id)
    await record(world, run_id)
    assert await scenario_state(world) == (True, 1)


async def test_a_scenario_outside_shadow_and_a_run_that_is_not_a_suite_are_left_alone(
    world: World,
) -> None:
    assert await record(world, await finish_run(world, PASS, kind=RunKind.explore)) == []
    assert await scenario_state(world) == (True, 0)
    async with world.app.state.session_factory() as session:
        row = await session.get(ScenarioRow, world.scenario_id)
        assert row is not None
        row.in_shadow = False
        await session.commit()
    await record(world, await finish_run(world, PASS))
    assert await scenario_state(world) == (False, 0)


async def test_the_gate_can_ask_which_scenarios_and_targets_are_in_shadow(
    client: httpx.AsyncClient, admin_headers: dict[str, str], world: World
) -> None:
    other = uuid.uuid4()
    async with world.app.state.session_factory() as session:
        assert await shadowed_scenario_ids(session, []) == set()
        assert await shadowed_scenario_ids(session, [world.scenario_id, other]) == {
            world.scenario_id
        }
        assert await target_in_shadow(session, world.target_id) is False
        assert await target_in_shadow(session, other) is False
    await put_target_in_shadow(client, admin_headers, world)
    async with world.app.state.session_factory() as session:
        assert await target_in_shadow(session, world.target_id) is True


async def test_only_an_admin_can_put_a_target_in_shadow(
    client: httpx.AsyncClient, member_headers: dict[str, str], world: World
) -> None:
    response = await client.patch(
        f"{TARGETS_PATH}/{world.target_id}", json={"in_shadow": True}, headers=member_headers
    )
    assert response.status_code == 403
    null_response = await client.patch(
        f"{TARGETS_PATH}/{world.target_id}", json={"in_shadow": None}, headers=member_headers
    )
    assert null_response.status_code == 422


async def test_a_target_leaves_shadow_after_clean_suite_runs_in_a_row(
    client: httpx.AsyncClient, admin_headers: dict[str, str], world: World
) -> None:
    await put_target_in_shadow(client, admin_headers, world)
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, PASS))
    assert await target_state(world) == (True, 2)
    graduated = await record(world, await finish_run(world, PASS))
    assert world.target_id in graduated
    assert await target_state(world) == (False, REQUIRED)


async def test_a_failing_run_delays_the_target(
    client: httpx.AsyncClient, admin_headers: dict[str, str], world: World
) -> None:
    await put_target_in_shadow(client, admin_headers, world)
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, VerdictStatus.fail))
    await record(world, await finish_run(world, PASS))
    await record(world, await finish_run(world, PASS))
    assert await target_state(world) == (True, 2)
    graduated = await record(world, await finish_run(world, PASS))
    assert world.target_id in graduated
    assert await target_state(world) == (False, REQUIRED)
