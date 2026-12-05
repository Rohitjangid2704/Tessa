from uuid import UUID

from fastapi import APIRouter

from tessa_api.deps import SessionDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.traceability import TraceabilityView
from tessa_api.services import traceability as traceability_service

router = APIRouter(tags=["traceability"])


@router.get(
    "/targets/{target_id}/traceability",
    response_model=TraceabilityView,
    summary="Traceability from criteria to scenarios and verdicts, with two coverage numbers",
    responses=error_responses(401, 403, 404, 422),
)
async def read_traceability(
    target_id: UUID, user: ViewerUser, session: SessionDep
) -> TraceabilityView:
    return await traceability_service.build_traceability(session, target_id)
