import uuid
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import CoverageCellRow, RunRow, RunScenarioRow, ScenarioRow
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import (
    CellStatus,
    RunKind,
    RunScenarioStatus,
    ScenarioStatus,
    VerdictStatus,
)
from tessa_api.schemas.traceability import (
    CoverageNumbers,
    TraceabilityCriterion,
    TraceabilityScenario,
    TraceabilityView,
)
from tessa_api.services.cell_rules import CellKey
from tessa_api.services.coverage import find_baseline_plan
from tessa_api.services.manifest_criteria import manifest_criteria, string_items
from tessa_api.services.plans import latest_valid_bundle
from tessa_api.services.scenario_lifecycle import AUTHORED_KEY
from tessa_api.services.targets import get_target

DEAD_STATUSES = (ScenarioStatus.retired, ScenarioStatus.rejected)
REVIEWED_STATUSES = frozenset({ScenarioStatus.accepted, ScenarioStatus.in_review})
VERDICT_RUN_KINDS = (RunKind.suite, RunKind.generate)
NO_COVERAGE = CoverageNumbers(cells_total=0, cells_covered=0, cells_proving_criteria=0)


@dataclass(frozen=True, slots=True)
class LastVerdict:
    run_id: uuid.UUID
    verdict: Verdict


@dataclass(frozen=True, slots=True)
class LiveScenario:
    id: uuid.UUID
    key: str | None
    title: str
    status: ScenarioStatus
    broken_requirement: bool
    cell: CellKey | None
    proves: list[str]
    from_code: bool


def parsed_verdict(raw: Mapping[str, Any]) -> Verdict | None:
    try:
        return Verdict.model_validate(raw)
    except ValidationError:
        return None


async def live_scenarios(session: AsyncSession, target_id: uuid.UUID) -> list[LiveScenario]:
    role = ScenarioRow.parsed["role"].astext
    interface_id = ScenarioRow.parsed["interface_id"].astext
    rows = await session.execute(
        select(
            ScenarioRow.id,
            ScenarioRow.provenance[AUTHORED_KEY].astext,
            ScenarioRow.title,
            ScenarioRow.status,
            ScenarioRow.broken_requirement,
            ScenarioRow.feature_id,
            role,
            interface_id,
            ScenarioRow.parsed["proves"],
            ScenarioRow.parsed["from_code"].as_boolean(),
        )
        .where(
            ScenarioRow.target_id == target_id,
            ScenarioRow.status.not_in(DEAD_STATUSES),
            or_(
                ScenarioRow.parsed["synthetic"].is_(None),
                ScenarioRow.parsed["synthetic"].as_boolean().is_(False),
            ),
        )
        .order_by(ScenarioRow.title, ScenarioRow.id)
    )
    return [
        LiveScenario(
            id=scenario_id,
            key=key,
            title=title,
            status=status,
            broken_requirement=broken,
            cell=None if feature_id is None else (feature_id, role_id or "", interface or ""),
            proves=string_items(proves),
            from_code=from_code is True,
        )
        for (
            scenario_id,
            key,
            title,
            status,
            broken,
            feature_id,
            role_id,
            interface,
            proves,
            from_code,
        ) in rows
    ]


async def latest_verdicts(
    session: AsyncSession, target_id: uuid.UUID
) -> dict[uuid.UUID, LastVerdict]:
    rows = await session.execute(
        select(RunScenarioRow.scenario_id, RunScenarioRow.run_id, RunScenarioRow.verdict)
        .ext(distinct_on(RunScenarioRow.scenario_id))
        .join(ScenarioRow, ScenarioRow.id == RunScenarioRow.scenario_id)
        .join(RunRow, RunRow.id == RunScenarioRow.run_id)
        .where(
            ScenarioRow.target_id == target_id,
            RunScenarioRow.status == RunScenarioStatus.finished,
            RunScenarioRow.verdict.is_not(None),
            RunScenarioRow.verdict["status"].astext != VerdictStatus.skipped.value,
            RunRow.kind.in_(VERDICT_RUN_KINDS),
        )
        .order_by(
            RunScenarioRow.scenario_id,
            RunScenarioRow.finished_at.desc().nulls_last(),
            RunScenarioRow.created_at.desc(),
        )
    )
    found: dict[uuid.UUID, LastVerdict] = {}
    for scenario_id, run_id, raw in rows:
        verdict = parsed_verdict(raw)
        if verdict is not None:
            found[scenario_id] = LastVerdict(run_id, verdict)
    return found


def to_view(item: LiveScenario, verdicts: Mapping[uuid.UUID, LastVerdict]) -> TraceabilityScenario:
    last = verdicts.get(item.id)
    return TraceabilityScenario(
        scenario_id=item.id,
        key=item.key,
        title=item.title,
        status=item.status,
        broken_requirement=item.broken_requirement,
        last_verdict=None if last is None else last.verdict,
        last_run_id=None if last is None else last.run_id,
    )


async def coverage_numbers(
    session: AsyncSession,
    target_id: uuid.UUID,
    bundle_id: uuid.UUID,
    proving_cells: frozenset[CellKey],
) -> CoverageNumbers:
    plan = await find_baseline_plan(session, target_id, bundle_id)
    if plan is None:
        return NO_COVERAGE
    rows = await session.execute(
        select(
            CoverageCellRow.feature_id,
            CoverageCellRow.role,
            CoverageCellRow.interface_id,
            CoverageCellRow.status,
        ).where(CoverageCellRow.plan_id == plan.id)
    )
    total = covered = proving = 0
    for feature_id, role, interface_id, status in rows:
        total += 1
        if status is not CellStatus.covered:
            continue
        covered += 1
        if (feature_id, role, interface_id) in proving_cells:
            proving += 1
    return CoverageNumbers(cells_total=total, cells_covered=covered, cells_proving_criteria=proving)


def empty_view(target_id: uuid.UUID) -> TraceabilityView:
    return TraceabilityView(
        target_id=target_id,
        bundle_id=None,
        criteria=[],
        criteria_without_scenarios=[],
        scenarios_without_criteria=[],
        coverage=NO_COVERAGE,
    )


async def build_traceability(session: AsyncSession, target_id: uuid.UUID) -> TraceabilityView:
    target = await get_target(session, target_id)
    bundle = await latest_valid_bundle(session, target.id)
    if bundle is None:
        return empty_view(target.id)
    declared = manifest_criteria(bundle.manifest)
    known = {item.criterion.id for item in declared}
    scenarios = await live_scenarios(session, target.id)
    verdicts = await latest_verdicts(session, target.id)
    views = {item.id: to_view(item, verdicts) for item in scenarios}
    by_criterion: dict[str, list[TraceabilityScenario]] = defaultdict(list)
    for item in scenarios:
        for criterion_id in item.proves:
            by_criterion[criterion_id].append(views[item.id])
    criteria = [
        TraceabilityCriterion(
            id=entry.criterion.id,
            feature_id=entry.feature_id,
            statement=entry.criterion.statement,
            origin=entry.criterion.origin,
            scenarios=by_criterion.get(entry.criterion.id, []),
        )
        for entry in declared
    ]
    proving_cells: frozenset[CellKey] = frozenset(
        cell
        for item in scenarios
        if (cell := item.cell) is not None
        and item.status is ScenarioStatus.accepted
        and known.intersection(item.proves)
    )
    return TraceabilityView(
        target_id=target.id,
        bundle_id=bundle.id,
        criteria=criteria,
        criteria_without_scenarios=[item.id for item in criteria if not item.scenarios],
        scenarios_without_criteria=[
            views[item.id]
            for item in scenarios
            if item.status in REVIEWED_STATUSES and (item.from_code or not item.proves)
        ],
        coverage=await coverage_numbers(session, target.id, bundle.id, proving_cells),
    )
