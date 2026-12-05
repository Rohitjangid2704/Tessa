from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import select

from tessa_api.db.models import RunRow
from tessa_api.deps import SessionDep, SettingsDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.enums import RunKind, RunStatus
from tessa_api.schemas.reports import TrustBlock
from tessa_api.services.run_stats import read_run_stats
from tessa_api.services.run_views import get_run_row
from tessa_api.services.trust import build_trust_block, empty_stats

router = APIRouter(tags=["trust"])


@router.get(
    "/trust",
    response_model=TrustBlock,
    summary="How far the verdicts of a run, or of the latest completed run, can be believed",
    responses=error_responses(401, 403, 404, 422),
)
async def read_trust(
    user: ViewerUser,
    session: SessionDep,
    settings: SettingsDep,
    run_id: Annotated[UUID | None, Query(description="the run to describe")] = None,
    target_id: Annotated[
        UUID | None, Query(description="the target whose latest completed run is described")
    ] = None,
) -> TrustBlock:
    row: RunRow | None
    if run_id is not None:
        row = await get_run_row(session, run_id)
    else:
        statement = (
            select(RunRow)
            .where(RunRow.status == RunStatus.completed, RunRow.kind != RunKind.hello)
            .order_by(RunRow.created_at.desc())
            .limit(1)
        )
        if target_id is not None:
            statement = statement.where(RunRow.target_id == target_id)
        row = await session.scalar(statement)
    scope = row.target_id if row is not None else target_id
    stats = await read_run_stats(session, row.id) if row is not None else empty_stats()
    return await build_trust_block(session, stats, scope, settings.calibration_min_labels)
