from uuid import UUID

from fastapi import APIRouter

from tessa_api.deps import SessionDep, ViewerOrServiceUser
from tessa_api.errors import error_responses
from tessa_api.schemas.impact import ImpactRequest, ImpactResult
from tessa_api.services import impact as impact_service

router = APIRouter(tags=["impact"])


@router.post(
    "/targets/{target_id}/impact",
    response_model=ImpactResult,
    summary="Map the changed files of a pull request to features and pick the scenarios to run",
    responses=error_responses(401, 403, 404, 422),
)
async def read_impact(
    target_id: UUID, body: ImpactRequest, caller: ViewerOrServiceUser, session: SessionDep
) -> ImpactResult:
    return await impact_service.analyse_impact(session, target_id, body.paths, body.limit)
