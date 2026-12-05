import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import BundleRow, CoverageCellRow, RunRow, RunScenarioRow, ScenarioRow
from tessa_api.schemas.enums import (
    CellStatus,
    MutationOutcome,
    RunKind,
    RunStatus,
    ScenarioStatus,
    VerdictStatus,
)
from tessa_api.services.coverage import find_baseline_plan
from tessa_api.services.prompts.propose_history import (
    RECENT_DAYS,
    RECENT_RUNS,
    ProposeHistory,
    SurvivingMutant,
    summarize_failures,
    summarize_flaky,
    summarize_uncovered,
)
from tessa_api.services.proposal_mutants import load_mutant_facts

FINISHED_STATUSES = (RunStatus.completed, RunStatus.budget_exceeded)
FLAKY_SCAN_LIMIT = 500
UNCOVERED_STATUSES = (CellStatus.empty, CellStatus.needs_author)
FLAKY_STATUSES = (ScenarioStatus.accepted, ScenarioStatus.quarantined)


async def recent_run_ids(session: AsyncSession, target_id: uuid.UUID) -> list[uuid.UUID]:
    cutoff = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    rows = await session.scalars(
        select(RunRow.id)
        .where(
            RunRow.target_id == target_id,
            RunRow.kind == RunKind.suite,
            RunRow.status.in_(FINISHED_STATUSES),
            RunRow.finished_at >= cutoff,
        )
        .order_by(RunRow.finished_at.desc(), RunRow.id)
        .limit(RECENT_RUNS)
    )
    return list(rows)


async def failing_rows(
    session: AsyncSession, run_ids: list[uuid.UUID]
) -> list[tuple[uuid.UUID, str, str]]:
    if not run_ids:
        return []
    rows = await session.execute(
        select(RunScenarioRow.run_id, ScenarioRow.feature_id, ScenarioRow.title)
        .join(ScenarioRow, ScenarioRow.id == RunScenarioRow.scenario_id)
        .join(RunRow, RunRow.id == RunScenarioRow.run_id)
        .where(
            RunScenarioRow.run_id.in_(run_ids),
            RunScenarioRow.verdict["status"].astext == VerdictStatus.fail.value,
            ScenarioRow.feature_id.is_not(None),
        )
        .order_by(RunRow.finished_at.desc(), RunRow.id, ScenarioRow.title)
    )
    return [(run_id, feature_id, title) for run_id, feature_id, title in rows if feature_id]


async def flaky_rows(
    session: AsyncSession, target_id: uuid.UUID
) -> list[tuple[str | None, str, dict[str, Any] | None]]:
    rows = await session.execute(
        select(ScenarioRow.feature_id, ScenarioRow.title, ScenarioRow.provenance)
        .where(
            ScenarioRow.target_id == target_id,
            ScenarioRow.status.in_(FLAKY_STATUSES),
            ScenarioRow.provenance["flakiness"].is_not(None),
        )
        .order_by(ScenarioRow.feature_id, ScenarioRow.title, ScenarioRow.id)
        .limit(FLAKY_SCAN_LIMIT)
    )
    return [(feature_id, title, provenance) for feature_id, title, provenance in rows]


async def uncovered_rows(
    session: AsyncSession, target_id: uuid.UUID, bundle: BundleRow
) -> list[tuple[str, int]]:
    plan = await find_baseline_plan(session, target_id, bundle.id)
    if plan is None:
        return []
    rows = await session.execute(
        select(CoverageCellRow.feature_id, func.count())
        .where(CoverageCellRow.plan_id == plan.id, CoverageCellRow.status.in_(UNCOVERED_STATUSES))
        .group_by(CoverageCellRow.feature_id)
    )
    return [(feature_id, int(cells)) for feature_id, cells in rows]


async def surviving_mutants(
    session: AsyncSession, target_id: uuid.UUID, bundle: BundleRow
) -> tuple[SurvivingMutant, ...]:
    facts = await load_mutant_facts(session, target_id, bundle)
    return tuple(
        SurvivingMutant(
            key=item.key,
            name=item.name,
            description=item.description,
            survived_invariants=item.survived_invariants,
            feature_ids=item.feature_ids,
        )
        for item in facts
        if item.outcome is MutationOutcome.survived
    )


async def load_propose_history(
    session: AsyncSession, target_id: uuid.UUID, bundle: BundleRow, known: Collection[str]
) -> ProposeHistory:
    run_ids = await recent_run_ids(session, target_id)
    return ProposeHistory(
        runs_considered=len(run_ids),
        failing=summarize_failures(await failing_rows(session, run_ids), known),
        flaky=summarize_flaky(await flaky_rows(session, target_id), known),
        mutants=await surviving_mutants(session, target_id, bundle),
        uncovered=summarize_uncovered(await uncovered_rows(session, target_id, bundle), known),
    )
