import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import RunRow, RunScenarioRow, ScenarioRow, StepRow
from tessa_api.schemas.enums import (
    AdapterKind,
    RunKind,
    RunScenarioStatus,
    RunStatus,
    ScenarioStatus,
    StepFailureCode,
    VerdictStatus,
)
from tessa_api.schemas.repairs import RepairCandidate, RepairCandidateList
from tessa_api.services.scenario_lifecycle import AUTHORED_KEY, REPAIRED_KEY
from tessa_api.services.targets import get_target

SOURCE_PATH_KEY = "source_path"
RUN_WINDOW = 10
REASON_MAX_CHARS = 300
FINISHED_RUN_STATUSES = (RunStatus.completed, RunStatus.failed)
PENDING_REPAIR_STATUSES = frozenset({ScenarioStatus.validating, ScenarioStatus.in_review})
FAILED = VerdictStatus.fail.value
PASSED = VerdictStatus.pass_.value


@dataclass(frozen=True, slots=True)
class FailedStep:
    step: StepRow
    selector: str
    code: StepFailureCode


def pending_repair(row: ScenarioRow) -> bool:
    kept = row.provenance or {}
    return REPAIRED_KEY in kept and row.status in PENDING_REPAIR_STATUSES


def last_attempt(attempts: Sequence[Mapping[str, Any]]) -> int:
    numbers = [item["attempt"] for item in attempts if isinstance(item.get("attempt"), int)]
    return max(numbers, default=0)


def verdict_status(verdict: Mapping[str, Any] | None) -> str | None:
    status = None if verdict is None else verdict.get("status")
    return status if isinstance(status, str) else None


def failure_of(step: StepRow) -> FailedStep | None:
    response = step.response or {}
    raw = response.get("failure_code")
    target = response.get("failed_target")
    if step.ok is not False or step.adapter is not AdapterKind.browser:
        return None
    if not isinstance(raw, str) or not isinstance(target, str):
        return None
    try:
        code = StepFailureCode(raw)
    except ValueError:
        return None
    return FailedStep(step, target, code)


def reason_of(step: StepRow) -> str | None:
    failures = (step.tier0 or {}).get("failures") or []
    first = failures[0] if failures else None
    message = first.get("message") if isinstance(first, Mapping) else None
    if not isinstance(message, str) or not message:
        return None
    return message[:REASON_MAX_CHARS]


async def failed_step_of(
    session: AsyncSession, run_scenario: RunScenarioRow, step_index: int | None = None
) -> FailedStep | None:
    attempt = last_attempt(run_scenario.attempts)
    query = select(StepRow).where(
        StepRow.run_scenario_id == run_scenario.id,
        StepRow.attempt == attempt,
        StepRow.ok.is_(False),
        StepRow.adapter == AdapterKind.browser,
    )
    if step_index is not None:
        query = query.where(StepRow.index == step_index)
    steps = (await session.scalars(query.order_by(StepRow.index))).all()
    return next((found for found in map(failure_of, steps) if found is not None), None)


def feature_ids_of(row: ScenarioRow) -> list[str]:
    listed = row.parsed.get("feature_ids")
    found = [item for item in listed if isinstance(item, str)] if isinstance(listed, list) else []
    if row.feature_id is not None:
        found = [row.feature_id, *(item for item in found if item != row.feature_id)]
    return found


def text_of(provenance: Mapping[str, Any] | None, key: str) -> str | None:
    value = (provenance or {}).get(key)
    return value if isinstance(value, str) else None


async def last_passing_run(
    session: AsyncSession, scenario_id: uuid.UUID, before: datetime
) -> uuid.UUID | None:
    return await session.scalar(
        select(RunScenarioRow.run_id)
        .join(RunRow, RunRow.id == RunScenarioRow.run_id)
        .where(
            RunScenarioRow.scenario_id == scenario_id,
            RunScenarioRow.verdict["status"].astext == PASSED,
            RunRow.finished_at.is_not(None),
            RunRow.finished_at < before,
        )
        .order_by(RunRow.finished_at.desc())
        .limit(1)
    )


def newest_per_scenario(
    rows: Sequence[tuple[RunScenarioRow, ScenarioRow]], run_order: Mapping[uuid.UUID, int]
) -> list[tuple[RunScenarioRow, ScenarioRow]]:
    newest: dict[uuid.UUID, tuple[RunScenarioRow, ScenarioRow]] = {}
    for run_scenario, scenario in rows:
        held = newest.get(scenario.id)
        if held is None or run_order[run_scenario.run_id] < run_order[held[0].run_id]:
            newest[scenario.id] = (run_scenario, scenario)
    return list(newest.values())


def is_repairable(run_scenario: RunScenarioRow, scenario: ScenarioRow) -> bool:
    return (
        scenario.status is ScenarioStatus.accepted
        and not pending_repair(scenario)
        and run_scenario.scenario_version == scenario.version
        and verdict_status(run_scenario.verdict) == FAILED
    )


async def repair_candidates(
    session: AsyncSession, target_id: uuid.UUID, now: datetime | None = None
) -> RepairCandidateList:
    await get_target(session, target_id)
    moment = now or datetime.now(UTC)
    runs = (
        await session.execute(
            select(RunRow.id, RunRow.finished_at)
            .where(
                RunRow.target_id == target_id,
                RunRow.kind == RunKind.suite,
                RunRow.status.in_(FINISHED_RUN_STATUSES),
                RunRow.finished_at.is_not(None),
            )
            .order_by(RunRow.finished_at.desc())
            .limit(RUN_WINDOW)
        )
    ).all()
    if not runs:
        return RepairCandidateList(items=[], runs_considered=0)
    run_order = {run_id: position for position, (run_id, _) in enumerate(runs)}
    finished_at = dict(runs)
    pairs = (
        await session.execute(
            select(RunScenarioRow, ScenarioRow)
            .join(ScenarioRow, ScenarioRow.id == RunScenarioRow.scenario_id)
            .where(
                RunScenarioRow.run_id.in_(list(run_order)),
                RunScenarioRow.status == RunScenarioStatus.finished,
            )
        )
    ).all()
    items: list[RepairCandidate] = []
    for run_scenario, scenario in newest_per_scenario(
        [(first, second) for first, second in pairs], run_order
    ):
        if not is_repairable(run_scenario, scenario):
            continue
        failed = await failed_step_of(session, run_scenario)
        if failed is None or failed.code is not StepFailureCode.element_missing:
            continue
        ended = finished_at[run_scenario.run_id]
        if ended is None:
            continue
        items.append(await to_candidate(session, run_scenario, scenario, failed, ended, moment))
    items.sort(key=lambda item: item.failed_at, reverse=True)
    return RepairCandidateList(items=items, runs_considered=len(runs))


async def to_candidate(
    session: AsyncSession,
    run_scenario: RunScenarioRow,
    scenario: ScenarioRow,
    failed: FailedStep,
    ended: datetime,
    now: datetime,
) -> RepairCandidate:
    response = failed.step.response or {}
    page_url = response.get("url")
    return RepairCandidate(
        scenario_id=scenario.id,
        title=scenario.title,
        version=run_scenario.scenario_version,
        feature_ids=feature_ids_of(scenario),
        authored_id=text_of(scenario.provenance, AUTHORED_KEY),
        source_path=text_of(scenario.provenance, SOURCE_PATH_KEY),
        run_id=run_scenario.run_id,
        run_scenario_id=run_scenario.id,
        attempt=failed.step.attempt,
        step_id=failed.step.id,
        step_index=failed.step.index,
        step_label=failed.step.label,
        failure_code=failed.code,
        selector=failed.selector,
        reason=reason_of(failed.step),
        page_url=page_url if isinstance(page_url, str) else None,
        last_passing_run_id=await last_passing_run(session, scenario.id, ended),
        failed_at=ended,
        age_seconds=max(0, int((now - ended).total_seconds())),
    )
