import uuid
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import (
    BundleRow,
    EnvironmentRow,
    FindingRow,
    ProposalItemRow,
    ProposalRow,
    RunRow,
    ScenarioRow,
)
from tessa_api.schemas.enums import (
    BundleValidationStatus,
    FindingStatus,
    HealthCheckStatus,
    ProposalItemStatus,
    RunStatus,
    ScenarioStatus,
)
from tessa_api.schemas.setup import InFlightItem, SetupChecklist, SetupItem
from tessa_api.services.health_checks import overall_status
from tessa_api.services.targets import get_target

IN_FIX_STATUSES = (FindingStatus.in_fix, FindingStatus.verifying)


async def count(session: AsyncSession, statement: Select[Any]) -> int:
    return int(await session.scalar(statement) or 0)


async def read_setup_checklist(session: AsyncSession, target_id: uuid.UUID) -> SetupChecklist:
    target = await get_target(session, target_id)

    latest = (
        await session.execute(
            select(BundleRow.version, BundleRow.validation_status)
            .where(BundleRow.target_id == target_id)
            .order_by(BundleRow.version.desc())
            .limit(1)
        )
    ).first()
    bundle_done = latest is not None and latest[1] is BundleValidationStatus.valid
    if latest is None:
        bundle_detail = "No bundle has been uploaded."
    elif bundle_done:
        bundle_detail = f"Bundle version {latest[0]} is valid."
    else:
        bundle_detail = f"Bundle version {latest[0]} is invalid."

    required = await count(
        session,
        select(func.count()).where(EnvironmentRow.target_id == target_id, EnvironmentRow.required),
    )
    missing = await count(
        session,
        select(func.count()).where(
            EnvironmentRow.target_id == target_id,
            EnvironmentRow.required,
            EnvironmentRow.encrypted_value.is_(None),
        ),
    )
    environment_done = required > 0 and missing == 0
    if required == 0:
        environment_detail = "The bundle declares no environment variables yet."
    elif missing:
        environment_detail = f"{missing} of {required} required values are missing."
    else:
        environment_detail = f"All {required} required values are set."

    health = overall_status(target.health_report)
    health_done = health is HealthCheckStatus.ok

    completed_runs = await count(
        session,
        select(func.count()).where(
            RunRow.target_id == target_id, RunRow.status == RunStatus.completed
        ),
    )

    items = [
        SetupItem(
            id="bundle",
            title="A bundle is uploaded",
            done=bundle_done,
            detail=bundle_detail,
            next_step=None
            if bundle_done
            else "Run /tessa:discover in Claude Code, or upload the bundle on the target page.",
        ),
        SetupItem(
            id="environment",
            title="The environment is complete",
            done=environment_done,
            detail=environment_detail,
            next_step=None
            if environment_done
            else "Fill in the missing values in the target's environment.",
        ),
        SetupItem(
            id="health",
            title="The health checks are green",
            done=health_done,
            detail=f"The last health check was {health.value}.",
            next_step=None
            if health_done
            else "Run the health checks once the environment is complete.",
        ),
        SetupItem(
            id="run",
            title="The first run is done",
            done=completed_runs > 0,
            detail=f"{completed_runs} completed runs.",
            next_step=None
            if completed_runs
            else "Start a run with /tessa:run or from the plan page.",
        ),
    ]

    findings = await count(
        session,
        select(func.count()).where(
            FindingRow.target_id == target_id, FindingRow.status.in_(IN_FIX_STATUSES)
        ),
    )
    to_review = await count(
        session,
        select(func.count()).where(
            ScenarioRow.target_id == target_id, ScenarioRow.status == ScenarioStatus.in_review
        ),
    )
    selected = await count(
        session,
        select(func.count())
        .select_from(ProposalItemRow)
        .join(ProposalRow, ProposalRow.id == ProposalItemRow.proposal_id)
        .where(
            ProposalRow.target_id == target_id,
            ProposalItemRow.status == ProposalItemStatus.selected,
        ),
    )
    in_flight = [
        InFlightItem(
            id="findings_in_fix",
            title="Findings in fix or verifying",
            count=findings,
            next_step="Check the fix, re-run the scenario, then move the finding on."
            if findings
            else None,
        ),
        InFlightItem(
            id="scenarios_to_review",
            title="Scenarios waiting for review",
            count=to_review,
            next_step="Review them on the scenarios page." if to_review else None,
        ),
        InFlightItem(
            id="proposal_items",
            title="Proposal items selected but not authored",
            count=selected,
            next_step="Author them with /tessa:propose." if selected else None,
        ),
    ]
    return SetupChecklist(
        target_id=target_id,
        complete=all(item.done for item in items),
        items=items,
        in_flight=in_flight,
    )
