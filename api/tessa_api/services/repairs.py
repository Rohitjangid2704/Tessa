import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import RunRow, RunScenarioRow
from tessa_api.errors import ApiError
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.enums import StepFailureCode
from tessa_api.schemas.repairs import RepairedFrom, RepairLink, RepairLinkCreate
from tessa_api.services.repair_candidates import PENDING_REPAIR_STATUSES, failed_step_of, reason_of
from tessa_api.services.scenario_lifecycle import REPAIRED_KEY, conflict_error, locked_scenario


def refused(field: str, code: str, message: str) -> ApiError:
    detail = ErrorDetail(loc=["body", field], code=code, message=message)
    return ApiError(422, "validation_failed", message, [detail])


async def link_repair(
    session: AsyncSession, scenario_id: uuid.UUID, body: RepairLinkCreate
) -> RepairLink:
    row = await locked_scenario(session, scenario_id)
    if row.status not in PENDING_REPAIR_STATUSES:
        raise conflict_error(
            "The scenario has no new version that waits for review",
            ["scenario_id"],
            "no_pending_version",
            f"The scenario is {row.status.value}; upload the repaired scenario first",
        )
    run = await session.get(RunRow, body.run_id)
    if run is None or run.target_id != row.target_id:
        raise refused("run_id", "run_not_of_target", "The run does not belong to this target")
    executed = (
        await session.scalars(
            select(RunScenarioRow).where(
                RunScenarioRow.run_id == body.run_id, RunScenarioRow.scenario_id == row.id
            )
        )
    ).all()
    if not executed:
        raise refused("run_id", "scenario_not_in_run", "The run did not execute this scenario")
    for run_scenario in executed:
        failed = await failed_step_of(session, run_scenario, body.step_index)
        if failed is not None:
            break
    else:
        raise refused(
            "step_index",
            "not_a_failed_step",
            "That step did not fail on an element in the last attempt of the run",
        )
    if failed.code is not StepFailureCode.element_missing:
        raise refused(
            "step_index",
            "not_element_missing",
            f"The step failed with {failed.code.value}; only a missing element is repaired",
        )
    if run_scenario.scenario_version >= row.version:
        raise conflict_error(
            "The scenario is still the version the run executed",
            ["scenario_id"],
            "not_a_new_version",
            f"The scenario is at version {row.version}; upload the repaired scenario first",
        )
    reference = RepairedFrom(
        scenario_id=row.id,
        version=run_scenario.scenario_version,
        run_id=body.run_id,
        step_index=body.step_index,
        selector=failed.selector,
        failure_code=failed.code,
        reason=reason_of(failed.step),
    )
    kept = dict(row.provenance or {})
    kept[REPAIRED_KEY] = reference.model_dump(mode="json")
    row.provenance = kept
    await session.flush()
    return RepairLink(
        scenario_id=row.id, version=row.version, status=row.status, repaired_from=reference
    )
