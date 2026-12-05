from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from tessa_api.deps import MemberUser, SessionDep, SettingsDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.live_sessions import (
    LiveActionRequest,
    LiveActionResult,
    LiveCheckRequest,
    LiveCheckResult,
    LiveFinishRequest,
    LiveSession,
    LiveSessionCreate,
    LiveSessionPage,
    LiveSessionStatus,
    LiveTurnRequest,
    LiveTurnResult,
)
from tessa_api.services import live_sessions as live_service
from tessa_api.services.pagination import PageQuery, UnknownQueryRejected, page_query
from tessa_api.services.vault import VaultDep
from tessa_api.temporal_client import TemporalDep

router = APIRouter(tags=["live-sessions"])

LIVE_SESSION_SORT_KEYS = ("created_at",)
LiveSessionPageQuery = Annotated[
    PageQuery, Depends(page_query(LIVE_SESSION_SORT_KEYS, "-created_at"))
]


@router.post(
    "/live-sessions",
    status_code=201,
    response_model=LiveSession,
    summary="Open a live session on a QA target; never on production",
    responses=error_responses(401, 403, 404, 409, 422, 503),
    dependencies=[UnknownQueryRejected],
)
async def create_live_session(
    body: LiveSessionCreate,
    user: MemberUser,
    session: SessionDep,
    settings: SettingsDep,
    vault: VaultDep,
    temporal: TemporalDep,
) -> LiveSession:
    return await live_service.create_live_session(session, settings, vault, temporal, user, body)


@router.get(
    "/live-sessions",
    response_model=LiveSessionPage,
    summary="Live sessions, newest first; steps are left out of the list",
    responses=error_responses(401, 403, 422),
)
async def list_live_sessions(
    user: ViewerUser,
    session: SessionDep,
    temporal: TemporalDep,
    page: LiveSessionPageQuery,
    target_id: Annotated[UUID | None, Query(description="only sessions of this target")] = None,
    status: Annotated[list[LiveSessionStatus] | None, Query()] = None,
) -> LiveSessionPage:
    return await live_service.list_live_sessions(session, temporal, page, target_id, status)


@router.get(
    "/live-sessions/{session_id}",
    response_model=LiveSession,
    summary="One live session with its steps",
    responses=error_responses(401, 403, 404, 422),
    dependencies=[UnknownQueryRejected],
)
async def read_live_session(
    session_id: UUID, user: ViewerUser, session: SessionDep, temporal: TemporalDep
) -> LiveSession:
    return await live_service.read_live_session(session, temporal, session_id)


@router.post(
    "/live-sessions/{session_id}/actions",
    response_model=LiveActionResult,
    summary="Do one browser action; the owner or an admin only",
    responses=error_responses(401, 403, 404, 409, 422, 502, 503),
    dependencies=[UnknownQueryRejected],
)
async def send_live_action(
    session_id: UUID,
    body: LiveActionRequest,
    user: MemberUser,
    session: SessionDep,
    temporal: TemporalDep,
) -> LiveActionResult:
    return await live_service.send_action(session, temporal, user, session_id, body)


@router.post(
    "/live-sessions/{session_id}/turns",
    response_model=LiveTurnResult,
    summary="Send one chat message; the owner or an admin only",
    responses=error_responses(401, 403, 404, 409, 422, 502, 503),
    dependencies=[UnknownQueryRejected],
)
async def send_live_turn(
    session_id: UUID,
    body: LiveTurnRequest,
    user: MemberUser,
    session: SessionDep,
    temporal: TemporalDep,
) -> LiveTurnResult:
    return await live_service.send_turn(session, temporal, user, session_id, body)


@router.post(
    "/live-sessions/{session_id}/check",
    response_model=LiveCheckResult,
    summary="Check the end state of a conversation against criteria; the owner or an admin only",
    responses=error_responses(401, 403, 404, 409, 422, 502, 503),
    dependencies=[UnknownQueryRejected],
)
async def check_live_session(
    session_id: UUID,
    body: LiveCheckRequest,
    user: MemberUser,
    session: SessionDep,
    temporal: TemporalDep,
) -> LiveCheckResult:
    return await live_service.send_check(session, temporal, user, session_id, body)


@router.post(
    "/live-sessions/{session_id}/finish",
    response_model=LiveSession,
    summary="End the session; a claim is proven by replay before it becomes a finding",
    responses=error_responses(401, 403, 404, 409, 422, 502, 503),
    dependencies=[UnknownQueryRejected],
)
async def finish_live_session(
    session_id: UUID,
    body: LiveFinishRequest,
    user: MemberUser,
    session: SessionDep,
    temporal: TemporalDep,
) -> LiveSession:
    return await live_service.finish_session(session, temporal, user, session_id, body)
