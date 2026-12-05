import asyncio
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio.client import (
    WorkflowExecutionStatus,
    WorkflowHandle,
    WorkflowQueryFailedError,
    WorkflowUpdateFailedError,
)
from temporalio.service import RPCError, RPCStatusCode

from tessa_api.db.models import LiveSessionRow, LiveSessionStepRow
from tessa_api.db.models import Target as TargetRow
from tessa_api.db.models import User as UserRow
from tessa_api.errors import ApiError, forbidden, not_found
from tessa_api.ids import new_id
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.enums import UserRole
from tessa_api.schemas.explore_actions import (
    ClickAction,
    ElementRef,
    ExploreAction,
    NavigateAction,
    ReadAction,
    TypeAction,
)
from tessa_api.schemas.live_sessions import (
    LiveActionRequest,
    LiveActionResult,
    LiveCheckRequest,
    LiveCheckResult,
    LiveClaimStatus,
    LiveFinishRequest,
    LiveSession,
    LiveSessionCreate,
    LiveSessionKind,
    LiveSessionPage,
    LiveSessionStatus,
    LiveSessionStep,
    LiveStepKind,
    LiveTurnRequest,
    LiveTurnResult,
)
from tessa_api.schemas.live_temporal import (
    LIVE_ACT_UPDATE,
    LIVE_CHECK_UPDATE,
    LIVE_FINISH_UPDATE,
    LIVE_SESSION_WORKFLOW,
    LIVE_STATE_QUERY,
    LIVE_TURN_UPDATE,
    LiveActInput,
    LiveActOutput,
    LiveCheckInput,
    LiveCheckOutput,
    LiveFinishInput,
    LiveFinishOutput,
    LiveSessionInput,
    LiveSessionState,
    LiveTurnInput,
    LiveTurnOutput,
)
from tessa_api.services.pagination import PageQuery, SortableColumn, paginate, sortable
from tessa_api.services.plans import latest_valid_bundle
from tessa_api.services.question_answers import mappings_of
from tessa_api.services.run_guard import (
    assess_production,
    enforce_forced_tier,
    ensure_bundle_usable,
)
from tessa_api.services.targets import get_active_target
from tessa_api.services.vault import Vault
from tessa_api.settings import Settings
from tessa_api.temporal_client import TemporalGateway, WorkflowNotRunningError, temporal_unavailable

logger = logging.getLogger("tessa_api.live_sessions")

LIVE_WORKFLOW_ID_PREFIX = "live-session-"
OPEN_SESSIONS_PER_USER = 2
OPEN_SESSIONS_PER_TARGET = 5
EXECUTION_MARGIN = timedelta(minutes=5)
STEP_SUMMARY_MAX_CHARS = 200
TURN_SUMMARY_MAX_CHARS = 120
ACTION_TIMEOUT_SECONDS = 180.0
FINISH_TIMEOUT_SECONDS = 900.0
QUERY_TIMEOUT_SECONDS = 5.0
DESCRIBE_TIMEOUT_SECONDS = 5.0
RPC_TIMEOUT_MARGIN_SECONDS = 30.0
CLIPPED_SUFFIX = "..."

SESSION_SORT_COLUMNS: dict[str, SortableColumn] = {
    "created_at": sortable(LiveSessionRow.created_at, datetime),
}
SESSION_ID_COLUMN = sortable(LiveSessionRow.id, uuid.UUID)


class UpdateRefusedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class NewStep:
    index: int
    kind: LiveStepKind
    summary: str
    ok: bool
    url: str | None


@dataclass(frozen=True, slots=True)
class Progress:
    state: LiveSessionState | None = None
    actions_used: int | None = None
    last_url: str | None = None
    step: NewStep | None = None
    expire: bool = False


def live_workflow_id(session_id: uuid.UUID) -> str:
    return f"{LIVE_WORKFLOW_ID_PREFIX}{session_id}"


def clipped(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - len(CLIPPED_SUFFIX)] + CLIPPED_SUFFIX


def without_query(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def element_text(ref: ElementRef) -> str:
    return f"{ref.role} '{ref.name}'" if ref.name else ref.role


def action_summary(action: ExploreAction) -> str:
    if isinstance(action, NavigateAction):
        text = f"navigate to {without_query(action.url)}"
    elif isinstance(action, ClickAction):
        text = f"click {element_text(action.target)}"
    elif isinstance(action, TypeAction):
        text = f"type into {element_text(action.target)}"
        if action.submit:
            text += " and submit"
    elif isinstance(action, ReadAction):
        text = "read the page" if action.target is None else f"read {element_text(action.target)}"
    else:
        text = "finish"
    return clipped(text, STEP_SUMMARY_MAX_CHARS)


def turn_summary(message: str) -> str:
    return "say: " + clipped(" ".join(message.split()), TURN_SUMMARY_MAX_CHARS)


def manifest_role_ids(manifest: Mapping[str, Any] | None) -> frozenset[str]:
    if manifest is None:
        return frozenset()
    return frozenset(str(role["id"]) for role in mappings_of(manifest.get("roles")) if "id" in role)


def parse_status(value: object) -> LiveSessionStatus | None:
    try:
        return LiveSessionStatus(str(value))
    except ValueError:
        return None


def ended_status(state: LiveSessionState | None, expire: bool) -> LiveSessionStatus | None:
    status = None if state is None else parse_status(state.status)
    if status is not None and status is not LiveSessionStatus.open:
        return status
    return LiveSessionStatus.expired if expire else None


def settled_status(value: object, fallback: LiveSessionStatus) -> LiveSessionStatus:
    status = parse_status(value)
    if status is None or status is LiveSessionStatus.open:
        return fallback
    return status


def parse_claim_status(value: object) -> LiveClaimStatus:
    try:
        return LiveClaimStatus(str(value))
    except ValueError:
        return LiveClaimStatus.none


def production_refused(target_name: str) -> ApiError:
    return ApiError(
        409,
        "production_refused",
        f"{target_name} is a production target; live sessions never run on production",
    )


def target_not_ready(field: str, code: str, message: str) -> ApiError:
    detail = ErrorDetail(loc=["body", field], code=code, message=message)
    return ApiError(409, "target_not_ready", message, [detail])


def too_many_sessions(message: str) -> ApiError:
    return ApiError(409, "too_many_sessions", message)


def not_open_error(row: LiveSessionRow) -> ApiError:
    return ApiError(409, "session_not_open", f"The session is {row.status.value}")


def kind_mismatch_error(row: LiveSessionRow) -> ApiError:
    return ApiError(
        409,
        "session_kind_mismatch",
        f"This call does not fit a {row.kind.value} session",
    )


def session_unavailable() -> ApiError:
    return ApiError(502, "session_unavailable", "The session's workflow is gone")


def ensure_owner_or_admin(row: LiveSessionRow, user: UserRow) -> None:
    if row.created_by != user.id and user.role is not UserRole.admin:
        raise forbidden("Only the owner of the session or an admin can use it")


def to_step(row: LiveSessionStepRow) -> LiveSessionStep:
    return LiveSessionStep(
        index=row.index,
        kind=row.kind,
        summary=row.summary,
        ok=row.ok,
        url=row.url,
        at=row.at,
    )


def to_live_session(row: LiveSessionRow, steps: Sequence[LiveSessionStepRow]) -> LiveSession:
    return LiveSession(
        id=row.id,
        target_id=row.target_id,
        kind=row.kind,
        role=row.role,
        goal=row.goal,
        status=row.status,
        actions_used=row.actions_used,
        max_actions=row.max_actions,
        max_minutes=row.max_minutes,
        max_cost_usd=float(row.max_cost_usd),
        cost_usd=float(row.cost_usd),
        deadline_at=row.deadline_at,
        last_url=row.last_url,
        created_by=row.created_by,
        created_at=row.created_at,
        finished_at=row.finished_at,
        claim=row.claim,
        claim_status=row.claim_status,
        finding_id=row.finding_id,
        scenario_id=row.scenario_id,
        steps=[to_step(step) for step in steps],
    )


async def get_session_row(
    session: AsyncSession, session_id: uuid.UUID, lock: bool = False
) -> LiveSessionRow:
    row = await session.get(
        LiveSessionRow,
        session_id,
        with_for_update=True if lock else None,
        populate_existing=lock,
    )
    if row is None:
        raise not_found("Live session not found")
    return row


async def session_view(session: AsyncSession, row: LiveSessionRow) -> LiveSession:
    steps = await session.scalars(
        select(LiveSessionStepRow)
        .where(LiveSessionStepRow.session_id == row.id)
        .order_by(LiveSessionStepRow.index)
    )
    return to_live_session(row, list(steps.all()))


def end_session(row: LiveSessionRow, status: LiveSessionStatus, at: datetime) -> None:
    row.status = status
    row.finished_at = at


def merge_counts(row: LiveSessionRow, state: LiveSessionState | None) -> None:
    if state is None:
        return
    row.actions_used = max(row.actions_used, state.actions_used)
    row.cost_usd = max(row.cost_usd, Decimal(str(state.cost_usd)))
    if state.last_url is not None:
        row.last_url = state.last_url


async def save_progress(
    session: AsyncSession, session_id: uuid.UUID, progress: Progress
) -> LiveSessionRow:
    row = await get_session_row(session, session_id, lock=True)
    now = datetime.now(UTC)
    step = progress.step
    if step is not None:
        await session.execute(
            insert(LiveSessionStepRow)
            .values(
                id=new_id(),
                session_id=row.id,
                index=step.index,
                kind=step.kind,
                summary=step.summary,
                ok=step.ok,
                url=step.url,
                at=now,
            )
            .on_conflict_do_nothing(index_elements=["session_id", "index"])
        )
    if progress.actions_used is not None:
        row.actions_used = max(row.actions_used, progress.actions_used)
    if progress.last_url is not None:
        row.last_url = progress.last_url
    merge_counts(row, progress.state)
    ending = ended_status(progress.state, progress.expire)
    if ending is not None and row.status is LiveSessionStatus.open:
        end_session(row, ending, now)
    await session.commit()
    return row


async def mark_failed(session: AsyncSession, session_id: uuid.UUID) -> None:
    await session.execute(
        update(LiveSessionRow)
        .where(LiveSessionRow.id == session_id, LiveSessionRow.status == LiveSessionStatus.open)
        .values(status=LiveSessionStatus.failed, finished_at=datetime.now(UTC))
    )
    await session.commit()


async def workflow_handle(temporal: TemporalGateway, workflow_id: str) -> WorkflowHandle[Any, Any]:
    client = await temporal.connected_client()
    return client.get_workflow_handle(workflow_id)


async def send_update[R: BaseModel](
    temporal: TemporalGateway,
    workflow_id: str,
    name: str,
    argument: BaseModel,
    result_type: type[R],
    timeout_seconds: float,
) -> R:
    handle = await workflow_handle(temporal, workflow_id)
    try:
        async with asyncio.timeout(timeout_seconds):
            result: R = await handle.execute_update(
                name,
                argument,
                result_type=result_type,
                rpc_timeout=timedelta(seconds=timeout_seconds + RPC_TIMEOUT_MARGIN_SECONDS),
            )
    except WorkflowUpdateFailedError as error:
        logger.info(
            "live_session_update_refused",
            extra={"workflow_id": workflow_id, "update": name, "error": type(error).__name__},
        )
        raise UpdateRefusedError from error
    except RPCError as error:
        if error.status is RPCStatusCode.NOT_FOUND:
            raise WorkflowNotRunningError(workflow_id) from error
        logger.warning(
            "live_session_update_failed",
            extra={"workflow_id": workflow_id, "update": name, "error": type(error).__name__},
        )
        raise temporal_unavailable("could not reach the session") from error
    except TimeoutError as error:
        raise temporal_unavailable("the session did not answer in time") from error
    return result


async def read_state(temporal: TemporalGateway, workflow_id: str) -> LiveSessionState | None:
    try:
        handle = await workflow_handle(temporal, workflow_id)
        async with asyncio.timeout(QUERY_TIMEOUT_SECONDS):
            state: LiveSessionState = await handle.query(
                LIVE_STATE_QUERY,
                result_type=LiveSessionState,
                rpc_timeout=timedelta(seconds=QUERY_TIMEOUT_SECONDS + RPC_TIMEOUT_MARGIN_SECONDS),
            )
    except (ApiError, RPCError, TimeoutError, WorkflowQueryFailedError) as error:
        logger.warning(
            "live_session_state_unavailable",
            extra={"workflow_id": workflow_id, "error": type(error).__name__},
        )
        return None
    return state


async def workflow_is_running(temporal: TemporalGateway, workflow_id: str) -> bool:
    handle = await workflow_handle(temporal, workflow_id)
    try:
        async with asyncio.timeout(DESCRIBE_TIMEOUT_SECONDS):
            description = await handle.describe(
                rpc_timeout=timedelta(seconds=DESCRIBE_TIMEOUT_SECONDS + RPC_TIMEOUT_MARGIN_SECONDS)
            )
    except RPCError as error:
        if error.status is RPCStatusCode.NOT_FOUND:
            return False
        raise
    return description.status is WorkflowExecutionStatus.RUNNING


async def settle_overdue(
    session: AsyncSession, temporal: TemporalGateway, row: LiveSessionRow
) -> None:
    if row.status is not LiveSessionStatus.open or row.deadline_at > datetime.now(UTC):
        return
    try:
        if await workflow_is_running(temporal, row.workflow_id):
            return
    except (ApiError, RPCError, TimeoutError) as error:
        logger.warning(
            "live_session_liveness_unknown",
            extra={"workflow_id": row.workflow_id, "error": type(error).__name__},
        )
        return
    state = await read_state(temporal, row.workflow_id)
    await save_progress(session, row.id, Progress(state=state, expire=True))


async def call_update[R: BaseModel](
    session: AsyncSession,
    temporal: TemporalGateway,
    row: LiveSessionRow,
    name: str,
    argument: BaseModel,
    result_type: type[R],
    timeout_seconds: float = ACTION_TIMEOUT_SECONDS,
) -> R:
    await session.commit()
    try:
        return await send_update(
            temporal, row.workflow_id, name, argument, result_type, timeout_seconds
        )
    except WorkflowNotRunningError:
        await mark_failed(session, row.id)
        raise session_unavailable() from None
    except UpdateRefusedError:
        state = await read_state(temporal, row.workflow_id)
        saved = await save_progress(session, row.id, Progress(state=state))
        if saved.status is not LiveSessionStatus.open:
            raise not_open_error(saved) from None
        raise ApiError(409, "conflict", "The session refused the call") from None


async def open_session_for(
    session: AsyncSession, temporal: TemporalGateway, user: UserRow, session_id: uuid.UUID
) -> LiveSessionRow:
    row = await get_session_row(session, session_id)
    ensure_owner_or_admin(row, user)
    await settle_overdue(session, temporal, row)
    if row.status is not LiveSessionStatus.open:
        raise not_open_error(row)
    return row


async def count_open_sessions(
    session: AsyncSession, owner_id: uuid.UUID | None, target_id: uuid.UUID | None
) -> int:
    statement = (
        select(func.count())
        .select_from(LiveSessionRow)
        .where(
            LiveSessionRow.status == LiveSessionStatus.open,
            LiveSessionRow.deadline_at > datetime.now(UTC),
        )
    )
    if owner_id is not None:
        statement = statement.where(LiveSessionRow.created_by == owner_id)
    if target_id is not None:
        statement = statement.where(LiveSessionRow.target_id == target_id)
    return int(await session.scalar(statement) or 0)


async def ensure_capacity(session: AsyncSession, user_id: uuid.UUID, target_id: uuid.UUID) -> None:
    await session.execute(select(TargetRow.id).where(TargetRow.id == target_id).with_for_update())
    if await count_open_sessions(session, user_id, None) >= OPEN_SESSIONS_PER_USER:
        raise too_many_sessions(f"You already have {OPEN_SESSIONS_PER_USER} open live sessions")
    if await count_open_sessions(session, None, target_id) >= OPEN_SESSIONS_PER_TARGET:
        raise too_many_sessions(
            f"This target already has {OPEN_SESSIONS_PER_TARGET} open live sessions"
        )


async def create_live_session(
    session: AsyncSession,
    settings: Settings,
    vault: Vault,
    temporal: TemporalGateway,
    user: UserRow,
    body: LiveSessionCreate,
) -> LiveSession:
    target = await get_active_target(session, body.target_id)
    assessment = await assess_production(session, settings, vault, target)
    if assessment.production:
        await enforce_forced_tier(session, target, assessment)
        raise production_refused(target.name)
    bundle = ensure_bundle_usable(await latest_valid_bundle(session, target.id))
    if body.role not in manifest_role_ids(bundle.manifest):
        raise target_not_ready("role", "role_unknown", f"Role {body.role!r} is not in the bundle")
    await ensure_capacity(session, user.id, target.id)
    session_id = new_id()
    now = datetime.now(UTC)
    row = LiveSessionRow(
        id=session_id,
        target_id=target.id,
        created_by=user.id,
        kind=body.kind,
        role=body.role,
        goal=body.goal,
        status=LiveSessionStatus.open,
        max_actions=body.max_actions,
        max_minutes=body.max_minutes,
        max_cost_usd=Decimal(str(body.max_cost_usd)),
        actions_used=0,
        cost_usd=Decimal(0),
        deadline_at=now + timedelta(minutes=body.max_minutes),
        workflow_id=live_workflow_id(session_id),
        claim_status=LiveClaimStatus.none,
        created_at=now,
    )
    session.add(row)
    await session.commit()
    workflow_input = LiveSessionInput.model_validate(
        {
            "session_id": row.id,
            "target_id": row.target_id,
            "role": row.role,
            "goal": row.goal,
            "kind": row.kind.value,
            "max_actions": row.max_actions,
            "max_minutes": row.max_minutes,
            "max_cost_usd": body.max_cost_usd,
            "requested_by": user.id,
        }
    )
    try:
        await temporal.start_workflow(
            LIVE_SESSION_WORKFLOW,
            workflow_input,
            row.workflow_id,
            execution_timeout=timedelta(minutes=row.max_minutes) + EXECUTION_MARGIN,
        )
    except Exception:
        await mark_failed(session, row.id)
        raise
    return to_live_session(row, [])


async def list_live_sessions(
    session: AsyncSession,
    temporal: TemporalGateway,
    query: PageQuery,
    target_id: uuid.UUID | None,
    statuses: Sequence[LiveSessionStatus] | None,
) -> LiveSessionPage:
    statement = select(LiveSessionRow)
    if target_id is not None:
        statement = statement.where(LiveSessionRow.target_id == target_id)
    if statuses:
        statement = statement.where(LiveSessionRow.status.in_(list(statuses)))
    page = await paginate(session, statement, SESSION_SORT_COLUMNS, SESSION_ID_COLUMN, query)
    rows: list[LiveSessionRow] = [item[0] for item in page.rows]
    for row in rows:
        await settle_overdue(session, temporal, row)
    return LiveSessionPage(
        items=[to_live_session(row, []) for row in rows],
        next_cursor=page.next_cursor,
        total=page.total,
    )


async def read_live_session(
    session: AsyncSession, temporal: TemporalGateway, session_id: uuid.UUID
) -> LiveSession:
    row = await get_session_row(session, session_id)
    await settle_overdue(session, temporal, row)
    return await session_view(session, row)


async def send_action(
    session: AsyncSession,
    temporal: TemporalGateway,
    user: UserRow,
    session_id: uuid.UUID,
    body: LiveActionRequest,
) -> LiveActionResult:
    row = await open_session_for(session, temporal, user, session_id)
    if row.kind is not LiveSessionKind.browser:
        raise kind_mismatch_error(row)
    argument = LiveActInput.model_validate({"action": body.action.model_dump(mode="json")})
    output = await call_update(session, temporal, row, LIVE_ACT_UPDATE, argument, LiveActOutput)
    state = await read_state(temporal, row.workflow_id)
    step = NewStep(
        index=output.index,
        kind=LiveStepKind.action,
        summary=action_summary(body.action),
        ok=output.ok,
        url=output.url,
    )
    progress = Progress(
        state=state,
        actions_used=max(row.max_actions - output.actions_left, 0),
        last_url=output.url,
        step=step,
    )
    await save_progress(session, row.id, progress)
    return LiveActionResult.model_validate(output.model_dump(mode="json"))


async def send_turn(
    session: AsyncSession,
    temporal: TemporalGateway,
    user: UserRow,
    session_id: uuid.UUID,
    body: LiveTurnRequest,
) -> LiveTurnResult:
    row = await open_session_for(session, temporal, user, session_id)
    if row.kind is not LiveSessionKind.chat:
        raise kind_mismatch_error(row)
    argument = LiveTurnInput.model_validate({"message": body.message})
    output = await call_update(session, temporal, row, LIVE_TURN_UPDATE, argument, LiveTurnOutput)
    state = await read_state(temporal, row.workflow_id)
    step = NewStep(
        index=output.index,
        kind=LiveStepKind.turn,
        summary=turn_summary(body.message),
        ok=output.error is None,
        url=None,
    )
    await save_progress(session, row.id, Progress(state=state, step=step))
    return LiveTurnResult.model_validate(output.model_dump(mode="json"))


async def send_check(
    session: AsyncSession,
    temporal: TemporalGateway,
    user: UserRow,
    session_id: uuid.UUID,
    body: LiveCheckRequest,
) -> LiveCheckResult:
    row = await open_session_for(session, temporal, user, session_id)
    argument = LiveCheckInput.model_validate({"criteria": body.criteria})
    output = await call_update(session, temporal, row, LIVE_CHECK_UPDATE, argument, LiveCheckOutput)
    state = await read_state(temporal, row.workflow_id)
    await save_progress(session, row.id, Progress(state=state))
    return LiveCheckResult.model_validate(output.model_dump(mode="json"))


async def finish_session(
    session: AsyncSession,
    temporal: TemporalGateway,
    user: UserRow,
    session_id: uuid.UUID,
    body: LiveFinishRequest,
) -> LiveSession:
    row = await open_session_for(session, temporal, user, session_id)
    assertion = None if body.assertion is None else body.assertion.model_dump(mode="json")
    argument = LiveFinishInput.model_validate(
        {
            "claim": body.claim,
            "assertion": assertion,
            "save_as_scenario": body.save_as_scenario,
            "scenario_title": body.scenario_title,
        }
    )
    output = await call_update(
        session,
        temporal,
        row,
        LIVE_FINISH_UPDATE,
        argument,
        LiveFinishOutput,
        timeout_seconds=FINISH_TIMEOUT_SECONDS,
    )
    state = await read_state(temporal, row.workflow_id)
    saved = await get_session_row(session, row.id, lock=True)
    saved.claim = body.claim
    saved.claim_status = parse_claim_status(output.claim_status)
    saved.finding_id = output.finding_id
    saved.scenario_id = output.scenario_id
    final_status = settled_status(output.status, LiveSessionStatus.finished)
    end_session(saved, final_status, datetime.now(UTC))
    merge_counts(saved, state)
    await session.commit()
    return await session_view(session, saved)
