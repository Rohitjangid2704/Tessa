import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import BundleRow, RunScenarioRow, ScenarioProvenanceRow, ScenarioRow
from tessa_api.errors import ApiError
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.enums import ReviewDecision, VerdictStatus
from tessa_api.schemas.scenarios import ScenarioDryRun
from tessa_api.schemas.streams import IngestEvent
from tessa_api.services.findings.broken_requirement import (
    BrokenRequirement,
    CriterionRef,
    broken_requirement_severity,
    file_broken_requirement,
)
from tessa_api.services.manifest_criteria import manifest_criteria, proves_of

DRY_RUN_FAILED_CODE = "dry_run_failed"
NOT_APPLICABLE_CODE = "broken_requirement_not_applicable"
NOTE_REQUIRED_CODE = "note_required"
NOT_A_FAILURE = frozenset({VerdictStatus.pass_, VerdictStatus.skipped})


@dataclass(frozen=True, slots=True)
class OpenedFinding:
    finding_id: uuid.UUID
    events: list[IngestEvent]


def not_applicable(message: str) -> ApiError:
    detail = ErrorDetail(
        loc=["body", "broken_requirement"], code=NOT_APPLICABLE_CODE, message=message
    )
    return ApiError(422, NOT_APPLICABLE_CODE, message, [detail])


def ensure_mark_allowed_by_request(decision: ReviewDecision, note: str | None) -> None:
    if decision is not ReviewDecision.accept:
        raise not_applicable("A broken requirement can only be marked when the decision is accept")
    if note is None or not note.strip():
        message = "A note that says why the requirement is broken is required"
        raise ApiError(
            422,
            "validation_failed",
            message,
            [ErrorDetail(loc=["body", "note"], code=NOTE_REQUIRED_CODE, message=message)],
        )


def failed_warning_present(validation: Mapping[str, Any]) -> bool:
    warnings = validation.get("warnings") or []
    return any(
        isinstance(item, Mapping) and item.get("code") == DRY_RUN_FAILED_CODE for item in warnings
    )


def failed_entries(raw: Sequence[Mapping[str, Any]]) -> list[ScenarioDryRun]:
    entries: list[ScenarioDryRun] = []
    for item in raw:
        try:
            entry = ScenarioDryRun.model_validate(item)
        except ValidationError:
            continue
        if entry.verdict.status not in NOT_A_FAILURE:
            entries.append(entry)
    return entries


async def latest_failed_dry_run(session: AsyncSession, row: ScenarioRow) -> ScenarioDryRun | None:
    stored = await session.scalar(
        select(ScenarioProvenanceRow.dry_runs).where(ScenarioProvenanceRow.scenario_id == row.id)
    )
    entries = failed_entries(stored or [])
    if not entries:
        return None
    current = set(
        await session.scalars(
            select(RunScenarioRow.id).where(
                RunScenarioRow.id.in_([entry.run_scenario_id for entry in entries]),
                RunScenarioRow.scenario_version == row.version,
            )
        )
    )
    for entry in reversed(entries):
        if entry.run_scenario_id in current:
            return entry
    return None


async def broken_requirement_claim(
    session: AsyncSession, row: ScenarioRow, note: str | None
) -> BrokenRequirement:
    criterion_ids = proves_of(row.parsed)
    if not criterion_ids:
        raise not_applicable("The scenario cites no criterion in proves")
    if not failed_warning_present(row.validation):
        raise not_applicable("The dry runs of the scenario did not fail")
    dry_run = await latest_failed_dry_run(session, row)
    if dry_run is None:
        raise not_applicable("No failed dry run of this version of the scenario is on record")
    bundle = await session.get(BundleRow, row.bundle_id)
    statements = {
        item.criterion.id: item.criterion.statement
        for item in manifest_criteria(None if bundle is None else bundle.manifest)
    }
    return BrokenRequirement(
        scenario=row,
        criteria=tuple(CriterionRef(item, statements.get(item)) for item in criterion_ids),
        dry_run=dry_run,
        review_note=note,
        severity=broken_requirement_severity(row, bundle),
    )


async def open_broken_requirement_finding(
    session: AsyncSession, claim: BrokenRequirement
) -> OpenedFinding:
    outcome = await file_broken_requirement(session, claim)
    finding_ids = [*outcome.created_ids, *outcome.updated_ids]
    return OpenedFinding(finding_id=finding_ids[0], events=list(outcome.events))
