from uuid import UUID

from fastapi import APIRouter

from tessa_api.deps import SessionDep, ViewerOrServiceUser
from tessa_api.errors import error_responses
from tessa_api.schemas.gate_decision import GateDecision
from tessa_api.services.gate import decide_gate

router = APIRouter(tags=["gate"])


@router.get(
    "/runs/{run_id}/gate",
    response_model=GateDecision,
    summary="The gate decision of a finished run, with the reason for every item",
    responses=error_responses(401, 403, 404, 409),
)
async def read_gate(run_id: UUID, caller: ViewerOrServiceUser, session: SessionDep) -> GateDecision:
    return await decide_gate(session, run_id)
