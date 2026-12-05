from uuid import UUID

from fastapi import APIRouter

from tessa_api.deps import SessionDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.bundle_watch import BundleWatch
from tessa_api.services import bundle_watch as watch_service
from tessa_api.services.pagination import UnknownQueryRejected

router = APIRouter(tags=["bundle_watch"])


@router.get(
    "/targets/{target_id}/bundle/watch",
    response_model=BundleWatch,
    summary="The commit of the latest valid bundle and the repository paths whose change "
    "should refresh its manifest",
    responses=error_responses(401, 403, 404, 422),
    dependencies=[UnknownQueryRejected],
)
async def read_bundle_watch(target_id: UUID, user: ViewerUser, session: SessionDep) -> BundleWatch:
    return await watch_service.read_bundle_watch(session, target_id)
