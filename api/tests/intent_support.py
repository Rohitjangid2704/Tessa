import copy
import uuid
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import select

from tessa_api.db.models import (
    BundleRow,
    FindingOccurrenceRow,
    FindingRow,
    RunScenarioRow,
    ScenarioRow,
)
from tessa_api.ids import new_id
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.criteria import (
    AcceptanceCriterion,
    CriterionOrigin,
    CriterionOriginKind,
)
from tessa_api.schemas.enums import (
    RunScenarioStatus,
    ScenarioStatus,
    VerdictStatus,
    VerdictTier,
)
from tessa_api.schemas.scenarios import ScenarioDryRun, ScenarioIssue
from tessa_api.services.scenario_lifecycle import complete_dry_runs
from tests.loop.support import run_row
from tests.stage_two.run_support import scenario_for, start_run
from tests.stage_two.support import OPEN_ISSUES, SCENARIOS_PATH, SeededTarget

CRITERION_ID = "open-issues-shown"
CRITERION_STATEMENT = "Staff see every open maintenance issue of their tenant"


def criterion_entry(
    criterion_id: str = CRITERION_ID, statement: str = CRITERION_STATEMENT
) -> dict[str, Any]:
    origin = CriterionOrigin(kind=next(iter(CriterionOriginKind)), ref="REQ-1", by="owner")
    criterion = AcceptanceCriterion(id=criterion_id, statement=statement, origin=origin)
    dumped: dict[str, Any] = criterion.model_dump(mode="json")
    return dumped


async def add_criteria(
    app: FastAPI, bundle_id: str, feature_id: str, entries: list[dict[str, Any]]
) -> None:
    async with app.state.session_factory() as session:
        bundle = await session.get(BundleRow, uuid.UUID(bundle_id))
        assert bundle is not None
        assert bundle.manifest is not None
        manifest = copy.deepcopy(bundle.manifest)
        for feature in manifest["features"]:
            if feature["id"] == feature_id:
                feature["criteria"] = entries
        bundle.manifest = manifest
        await session.commit()


async def new_run_id(
    client: httpx.AsyncClient, headers: dict[str, str], seeded: SeededTarget
) -> uuid.UUID:
    handle = await start_run(client, headers, seeded, key=f"run-{uuid.uuid4()}")
    return uuid.UUID(handle["run_id"])


async def staff_chat_scenario(app: FastAPI, run_id: uuid.UUID) -> uuid.UUID:
    run = await run_row(app, run_id)
    assert run.plan_id is not None
    scenario_id, _ = await scenario_for(app, run.plan_id, OPEN_ISSUES, "staff", "chat_sse")
    return scenario_id


def dry_run_verdict(status: VerdictStatus, reason: str | None) -> Verdict:
    return Verdict(
        status=status,
        tier=VerdictTier.code,
        confidence=None,
        reason_code=None if reason is None else "tier0_failed",
        reason=reason,
        skip_reason=None,
    )


async def put_in_review(
    app: FastAPI,
    scenario_id: uuid.UUID,
    run_id: uuid.UUID,
    proves: list[str],
    failed: bool,
) -> uuid.UUID:
    async with app.state.session_factory() as session:
        row = await session.get(ScenarioRow, scenario_id)
        assert row is not None
        row.status = ScenarioStatus.in_review
        row.parsed = {**row.parsed, "proves": proves}
        status = VerdictStatus.fail if failed else VerdictStatus.pass_
        verdict = dry_run_verdict(status, "The page hides closed rooms" if failed else None)
        run_scenario = RunScenarioRow(
            id=new_id(),
            run_id=run_id,
            scenario_id=scenario_id,
            scenario_version=row.version,
            role="staff",
            interface_id="chat_sse",
            attempts_total=1,
            status=RunScenarioStatus.finished,
            verdict=verdict.model_dump(mode="json"),
        )
        session.add(run_scenario)
        await session.flush()
        warnings = (
            [
                ScenarioIssue(
                    code="dry_run_failed",
                    pointer=None,
                    line=None,
                    column=None,
                    message="The scenario did not pass every dry run",
                )
            ]
            if failed
            else []
        )
        entry = ScenarioDryRun(run_id=run_id, run_scenario_id=run_scenario.id, verdict=verdict)
        await complete_dry_runs(session, scenario_id, [entry], warnings)
        await session.commit()
        return run_scenario.id


async def review(
    client: httpx.AsyncClient, headers: dict[str, str], scenario_id: uuid.UUID, **body: Any
) -> httpx.Response:
    return await client.post(f"{SCENARIOS_PATH}/{scenario_id}/review", json=body, headers=headers)


async def read_scenario(
    client: httpx.AsyncClient, headers: dict[str, str], scenario_id: uuid.UUID
) -> dict[str, Any]:
    response = await client.get(f"{SCENARIOS_PATH}/{scenario_id}", headers=headers)
    assert response.status_code == 200, response.text
    scenario: dict[str, Any] = response.json()
    return scenario


async def finding_rows(app: FastAPI) -> list[FindingRow]:
    async with app.state.session_factory() as session:
        return list((await session.scalars(select(FindingRow).order_by(FindingRow.id))).all())


async def occurrence_rows(app: FastAPI, finding_id: uuid.UUID) -> list[FindingOccurrenceRow]:
    async with app.state.session_factory() as session:
        rows = await session.scalars(
            select(FindingOccurrenceRow)
            .where(FindingOccurrenceRow.finding_id == finding_id)
            .order_by(FindingOccurrenceRow.seen_at, FindingOccurrenceRow.id)
        )
        return list(rows.all())
