import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from enum import StrEnum
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import RunRow, RunScenarioRow, ScenarioRow
from tessa_api.db.models import Target as TargetRow
from tessa_api.schemas.enums import RunKind, RunScenarioStatus, RunStatus, VerdictStatus

DEFAULT_SHADOW_PASSES = 3
SHADOW_KEY = "shadow"
EXECUTED_STATUSES = (RunScenarioStatus.finished, RunScenarioStatus.errored)
SPOILING_VERDICTS = frozenset({VerdictStatus.fail, VerdictStatus.flaky, VerdictStatus.uncertain})


class ShadowOutcome(StrEnum):
    passed = "passed"
    failed = "failed"


def is_shadowed(in_shadow: bool) -> bool:
    return in_shadow


def verdict_status_of(raw: Mapping[str, Any] | None) -> VerdictStatus | None:
    if raw is None or not isinstance(status := raw.get("status"), str):
        return None
    try:
        return VerdictStatus(status)
    except ValueError:
        return None


def outcome_of(statuses: Iterable[VerdictStatus | None]) -> ShadowOutcome | None:
    seen = set(statuses)
    if seen & SPOILING_VERDICTS:
        return ShadowOutcome.failed
    if VerdictStatus.pass_ in seen:
        return ShadowOutcome.passed
    return None


def counted_in(row: ScenarioRow, run_id: uuid.UUID) -> bool:
    raw = (row.provenance or {}).get(SHADOW_KEY)
    return isinstance(raw, dict) and raw.get("last_run_id") == str(run_id)


async def shadowed_scenario_ids(
    session: AsyncSession, scenario_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    if not scenario_ids:
        return set()
    rows = await session.scalars(
        select(ScenarioRow.id).where(
            ScenarioRow.id.in_(list(scenario_ids)), ScenarioRow.in_shadow.is_(True)
        )
    )
    return set(rows)


async def target_in_shadow(session: AsyncSession, target_id: uuid.UUID) -> bool:
    in_shadow = await session.scalar(select(TargetRow.in_shadow).where(TargetRow.id == target_id))
    return is_shadowed(bool(in_shadow))


async def scenario_outcomes(
    session: AsyncSession, run_id: uuid.UUID
) -> dict[uuid.UUID, ShadowOutcome]:
    rows = await session.execute(
        select(RunScenarioRow.scenario_id, RunScenarioRow.verdict)
        .join(ScenarioRow, ScenarioRow.id == RunScenarioRow.scenario_id)
        .where(
            RunScenarioRow.run_id == run_id,
            RunScenarioRow.status.in_(EXECUTED_STATUSES),
            ScenarioRow.in_shadow.is_(True),
        )
    )
    statuses: defaultdict[uuid.UUID, list[VerdictStatus | None]] = defaultdict(list)
    for scenario_id, verdict in rows:
        statuses[scenario_id].append(verdict_status_of(verdict))
    outcomes: dict[uuid.UUID, ShadowOutcome] = {}
    for scenario_id, seen in statuses.items():
        outcome = outcome_of(seen)
        if outcome is not None:
            outcomes[scenario_id] = outcome
    return outcomes


async def advance_scenarios(
    session: AsyncSession, run_id: uuid.UUID, required: int
) -> list[uuid.UUID]:
    outcomes = await scenario_outcomes(session, run_id)
    if not outcomes:
        return []
    rows = await session.scalars(
        select(ScenarioRow)
        .where(ScenarioRow.id.in_(list(outcomes)), ScenarioRow.in_shadow.is_(True))
        .order_by(ScenarioRow.id)
        .with_for_update()
    )
    graduated: list[uuid.UUID] = []
    for row in rows:
        if counted_in(row, run_id):
            continue
        passed = outcomes[row.id] is ShadowOutcome.passed
        row.shadow_passes = row.shadow_passes + 1 if passed else 0
        row.provenance = {**(row.provenance or {}), SHADOW_KEY: {"last_run_id": str(run_id)}}
        if row.shadow_passes >= required:
            row.in_shadow = False
            graduated.append(row.id)
    return graduated


async def advance_target(session: AsyncSession, run: RunRow, required: int) -> bool:
    if run.target_id is None:
        return False
    target = await session.get(TargetRow, run.target_id, with_for_update=True)
    if target is None or not target.in_shadow:
        return False
    run_ids = list(
        await session.scalars(
            select(RunRow.id)
            .where(
                RunRow.target_id == target.id,
                RunRow.kind == RunKind.suite,
                or_(RunRow.id == run.id, RunRow.status == RunStatus.completed),
            )
            .order_by(RunRow.created_at.desc(), RunRow.id.desc())
            .limit(required)
        )
    )
    rows = await session.execute(
        select(RunScenarioRow.run_id, RunScenarioRow.verdict).where(
            RunScenarioRow.run_id.in_(run_ids), RunScenarioRow.status.in_(EXECUTED_STATUSES)
        )
    )
    seen: dict[uuid.UUID, set[VerdictStatus | None]] = {run_id: set() for run_id in run_ids}
    for run_id, verdict in rows:
        seen[run_id].add(verdict_status_of(verdict))
    streak = 0
    for run_id in run_ids:
        if outcome_of(seen[run_id]) is not ShadowOutcome.passed:
            break
        streak += 1
    target.shadow_passes = streak
    if streak >= required:
        target.in_shadow = False
        return True
    return False


async def record_attempt_outcomes(
    session: AsyncSession, run_id: uuid.UUID, required: int = DEFAULT_SHADOW_PASSES
) -> list[uuid.UUID]:
    run = await session.get(RunRow, run_id)
    if run is None or run.kind is not RunKind.suite:
        return []
    graduated = await advance_scenarios(session, run_id, required)
    if await advance_target(session, run, required) and run.target_id is not None:
        graduated.append(run.target_id)
    await session.flush()
    return graduated
