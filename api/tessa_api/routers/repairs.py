from uuid import UUID

from fastapi import APIRouter

from tessa_api.deps import MemberUser, SessionDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.repairs import RepairCandidateList, RepairLink, RepairLinkCreate
from tessa_api.services import repair_candidates, repairs

router = APIRouter(tags=["repairs"])


@router.get(
    "/targets/{target_id}/repair-candidates",
    response_model=RepairCandidateList,
    summary="Scenarios whose last run failed on a browser element that is missing",
    responses=error_responses(401, 403, 404, 422),
)
async def list_repair_candidates(
    target_id: UUID, user: ViewerUser, session: SessionDep
) -> RepairCandidateList:
    return await repair_candidates.repair_candidates(session, target_id)


@router.post(
    "/scenarios/{scenario_id}/repair",
    response_model=RepairLink,
    summary="Record that the new version of a scenario repairs a missing element",
    responses=error_responses(401, 403, 404, 409, 422),
)
async def link_scenario_repair(
    scenario_id: UUID, body: RepairLinkCreate, user: MemberUser, session: SessionDep
) -> RepairLink:
    link = await repairs.link_repair(session, scenario_id, body)
    await session.commit()
    return link
