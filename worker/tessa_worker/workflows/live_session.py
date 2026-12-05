import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Literal
from uuid import UUID

from pydantic import ValidationError
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from tessa_api.schemas.enums import RunScenarioStatus, RunStatus
    from tessa_api.schemas.explore_actions import (
        ExploreAction,
        FinishAction,
        explore_action_adapter,
    )
    from tessa_api.schemas.goals import CRITERIA_MAX_COUNT
    from tessa_api.schemas.live_temporal import (
        LIVE_ACT_UPDATE,
        LIVE_CHECK_UPDATE,
        LIVE_ERROR_SESSION_CAPPED,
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
    from tessa_api.schemas.temporal import (
        CLOSE_BROWSER_SESSION_ACTIVITY,
        DRIVE_HEARTBEAT_TIMEOUT,
        EXECUTE_ACTION_ACTIVITY,
        GET_WORKER_TASK_QUEUE_ACTIVITY,
        OPEN_BROWSER_SESSION_ACTIVITY,
        SEND_TARGET_TURN_ACTIVITY,
        SESSION_CLOSE_MAX_ATTEMPTS,
        SESSION_CLOSE_START_TO_CLOSE,
        SIM_TURN_TEXT_MAX_CHARS,
        UPDATE_RUN_STATUS_ACTIVITY,
        VERIFY_BY_REPLAY_ACTIVITY,
        AgentGoal,
        CloseBrowserSessionInput,
        CloseBrowserSessionResult,
        ExecuteActionInput,
        ExecuteActionResult,
        GetWorkerTaskQueueResult,
        OpenBrowserSessionInput,
        OpenBrowserSessionResult,
        SendTargetTurnInput,
        SendTargetTurnResult,
        UpdateRunStatusInput,
        UpdateRunStatusResult,
        VerifyByReplayInput,
        VerifyByReplayResult,
    )
    from tessa_worker.activities.explore_models import (
        SETTLE_PENDING_CANDIDATES,
        SettlePendingCandidatesInput,
        SettlePendingCandidatesResult,
    )
    from tessa_worker.activities.live_models import (
        CheckLiveChatInput,
        ExportLiveScenarioInput,
        ExportLiveScenarioResult,
        PrepareLiveSessionInput,
        PrepareLiveSessionResult,
        ReadObservationInput,
        ReadObservationResult,
        ReadTurnInput,
        ReadTurnResult,
    )
    from tessa_worker.activities.names import (
        BEGIN_SCENARIO_ATTEMPT,
        CHECK_LIVE_CHAT,
        EXPORT_LIVE_SCENARIO,
        FINISH_RUN_SCENARIO,
        PREPARE_LIVE_SESSION,
        READ_LIVE_OBSERVATION,
        READ_LIVE_TURN,
        RECORD_SCENARIO_ATTEMPT,
    )
    from tessa_worker.activities.run_models import (
        BeginScenarioAttemptInput,
        FinishRunScenarioInput,
        RecordScenarioAttemptInput,
    )
    from tessa_worker.lab.live.caps import (
        CapKind,
        Caps,
        actions_left,
        idle_expired,
        reached_cap,
        replay_timeout,
        wait_before_recheck,
    )
    from tessa_worker.lab.live.claims import ClaimError, claim_action
    from tessa_worker.verdicts import uncertain_verdict
    from tessa_worker.workflows.calls import (
        call_activity,
        call_activity_without_argument,
        call_activity_without_result,
        failure_text,
    )

SessionStatus = Literal["open", "finished", "failed", "expired", "capped"]
ClaimStatus = Literal["confirmed", "not_confirmed", "none"]
FinishStatus = Literal["finished", "capped", "expired"]

NO_RETRY = RetryPolicy(maximum_attempts=1)
PREPARE_START_TO_CLOSE = timedelta(seconds=90)
OBSERVE_START_TO_CLOSE = timedelta(seconds=30)
EXPORT_START_TO_CLOSE = timedelta(seconds=90)
CHECK_START_TO_CLOSE = timedelta(seconds=120)
SESSION_QUEUE_WAIT = timedelta(seconds=30)
ACTIVITY_MARGIN = timedelta(seconds=60)
OPEN_TIMEOUT_FACTOR = 3
ACTION_TIMEOUT_FACTOR = 2
DEFAULT_STEP_TIMEOUT_SECONDS = 60
OPEN_FAILED = "session_open_failed"
SESSION_CLOSED = "session_closed"
SESSION_LOST = "session_lost"
LOST_SESSION_ERRORS = frozenset({"session_not_found", "session_broken"})
LIVE_RECORDED = "live_session_recorded"
LIVE_RECORDED_REASON = "recorded by a live session, not graded"
CHAT_CLAIM_REASON = "a claim is proven by replaying browser actions; check a chat with check"
CHAT_SAVE_REASON = "a chat session cannot be saved as a scenario yet"
BROWSER_ONLY = "act needs a browser session"
CHAT_ONLY = "turn needs a chat session"
CHECK_NEEDS_CHAT = "check needs a chat session"
LIVE_STATUSES = frozenset({"open", "capped"})


def root_application_error(error: BaseException) -> ApplicationError | None:
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, ApplicationError):
            return current
        current = current.__cause__
    return None


def error_type_of(error: ActivityError) -> str | None:
    cause = root_application_error(error)
    return None if cause is None else cause.type


def check_problem(code: str, message: str) -> LiveCheckOutput:
    result = {
        "index": 0,
        "criterion": "",
        "kind": "unknown",
        "status": "uncertain",
        "code": code,
        "message": message,
    }
    return LiveCheckOutput(results=[result], passed=None)


def reasons_with(reasons: list[str], why: str | None) -> None:
    if why:
        reasons.append(why)


@workflow.defn(name=LIVE_SESSION_WORKFLOW)
class LiveSessionWorkflow:
    @workflow.init
    def __init__(self, request: LiveSessionInput) -> None:
        now = workflow.now()
        self.request = request
        self.caps = Caps(
            max_actions=request.max_actions,
            max_cost_usd=request.max_cost_usd,
            deadline_at=now + timedelta(minutes=request.max_minutes),
        )
        self.goal = AgentGoal(statement=request.goal, kind=request.goal_kind, success_criteria=[])
        self.status: SessionStatus = "open"
        self.actions_used = 0
        self.cost_usd = 0.0
        self.last_url: str | None = None
        self.observation: str | None = None
        self.last_activity = now
        self.wake = False
        self.busy = 0
        self.ready = False
        self.closing = False
        self.settled = False
        self.lock = asyncio.Lock()
        self.run_id: UUID | None = None
        self.run_scenario_id: UUID | None = None
        self.interface_id = ""
        self.sim_session_id: UUID | None = None
        self.step_timeout_seconds = DEFAULT_STEP_TIMEOUT_SECONDS
        self.session_queue: str | None = None
        self.browser_session_id: UUID | None = None
        self.session_open = False
        self.finished: LiveFinishOutput | None = None

    @workflow.run
    async def run(self, request: LiveSessionInput) -> LiveSessionState:
        try:
            await self.open_session()
            await self.serve()
        except asyncio.CancelledError:
            self.status = "failed"
            await self.shut_down(RunStatus.canceled, "the session was canceled")
            raise
        await self.drain_handlers()
        await self.shut_down(RunStatus.completed, None)
        return self.state_of()

    @workflow.query(name=LIVE_STATE_QUERY)
    def state(self) -> LiveSessionState:
        return self.state_of()

    @workflow.update(name=LIVE_ACT_UPDATE)
    async def act(self, request: LiveActInput) -> LiveActOutput:
        await workflow.wait_condition(lambda: self.ready or self.closing)
        async with self.engaged():
            return await self.perform_act(request)

    @workflow.update(name=LIVE_TURN_UPDATE)
    async def turn(self, request: LiveTurnInput) -> LiveTurnOutput:
        await workflow.wait_condition(lambda: self.ready or self.closing)
        async with self.engaged():
            return await self.perform_turn(request)

    @workflow.update(name=LIVE_CHECK_UPDATE)
    async def check(self, request: LiveCheckInput) -> LiveCheckOutput:
        await workflow.wait_condition(lambda: self.ready or self.closing)
        async with self.engaged():
            return await self.perform_check(request)

    @workflow.update(name=LIVE_FINISH_UPDATE)
    async def finish(self, request: LiveFinishInput) -> LiveFinishOutput:
        await workflow.wait_condition(lambda: self.ready or self.closing)
        async with self.engaged():
            return await self.perform_finish(request)

    @finish.validator
    def validate_finish(self, request: LiveFinishInput) -> None:
        try:
            claim_action(request.claim, request.assertion)
        except ClaimError as error:
            raise ValueError(str(error)) from None

    def state_of(self) -> LiveSessionState:
        return LiveSessionState(
            status=self.status,
            actions_used=self.actions_used,
            cost_usd=self.cost_usd,
            deadline_at=self.caps.deadline_at,
            last_url=self.last_url,
            run_id=self.run_id,
            observation=self.observation,
        )

    def touch(self) -> None:
        self.last_activity = workflow.now()
        self.wake = True

    @contextlib.asynccontextmanager
    async def engaged(self) -> AsyncIterator[None]:
        self.busy += 1
        self.touch()
        try:
            async with self.lock:
                yield
        finally:
            self.busy -= 1
            self.touch()

    async def open_session(self) -> None:
        request = self.request
        try:
            prepared = await call_activity(
                PREPARE_LIVE_SESSION,
                PrepareLiveSessionInput(
                    target_id=request.target_id,
                    role=request.role,
                    goal=request.goal,
                    goal_kind=request.goal_kind,
                    kind=request.kind,
                    max_cost_usd=request.max_cost_usd,
                    max_minutes=request.max_minutes,
                    requested_by=request.requested_by,
                ),
                PrepareLiveSessionResult,
                PREPARE_START_TO_CLOSE,
            )
        except ActivityError as error:
            raise await self.failed_open(error) from None
        self.run_id = prepared.run_id
        self.run_scenario_id = prepared.run_scenario_id
        self.interface_id = prepared.interface_id
        self.sim_session_id = prepared.sim_session_id
        self.step_timeout_seconds = prepared.step_timeout_seconds
        try:
            if request.kind == "browser":
                await self.open_browser(prepared)
            await call_activity_without_result(
                BEGIN_SCENARIO_ATTEMPT,
                BeginScenarioAttemptInput(run_scenario_id=prepared.run_scenario_id, attempt=0),
            )
        except ActivityError as error:
            raise await self.failed_open(error) from None
        self.touch()
        self.ready = True

    async def open_browser(self, prepared: PrepareLiveSessionResult) -> None:
        queue = await call_activity_without_argument(
            GET_WORKER_TASK_QUEUE_ACTIVITY, GetWorkerTaskQueueResult
        )
        self.session_queue = queue.task_queue
        goal = self.goal
        role = self.request.role
        timeout = timedelta(seconds=prepared.step_timeout_seconds * OPEN_TIMEOUT_FACTOR)
        opened: OpenBrowserSessionResult = await workflow.execute_activity(
            OPEN_BROWSER_SESSION_ACTIVITY,
            OpenBrowserSessionInput(run_id=prepared.run_id, role=role, goal=goal),
            result_type=OpenBrowserSessionResult,
            task_queue=queue.task_queue,
            start_to_close_timeout=timeout + ACTIVITY_MARGIN,
            schedule_to_start_timeout=SESSION_QUEUE_WAIT,
            heartbeat_timeout=DRIVE_HEARTBEAT_TIMEOUT,
            retry_policy=NO_RETRY,
        )
        self.browser_session_id = opened.browser_session_id
        self.session_open = True
        first = await self.observe(opened.snapshot_ref, [])
        self.observation = first.text
        self.last_url = first.url

    async def failed_open(self, error: ActivityError) -> ApplicationError:
        self.status = "failed"
        self.closing = True
        cause = root_application_error(error)
        kind = cause.type if cause is not None and cause.type else OPEN_FAILED
        message = cause.message if cause is not None else failure_text(error)
        await self.shut_down(RunStatus.failed, message)
        await workflow.wait_condition(workflow.all_handlers_finished)
        return ApplicationError(message, type=kind, non_retryable=True)

    async def serve(self) -> None:
        while not self.closing:
            now = workflow.now()
            quiet = self.busy == 0
            if quiet and (now >= self.caps.deadline_at or idle_expired(self.last_activity, now)):
                self.expire()
                break
            self.wake = False
            wait = wait_before_recheck(self.caps, self.last_activity, now, self.busy)
            with contextlib.suppress(TimeoutError):
                await workflow.wait_condition(lambda: self.closing or self.wake, timeout=wait)

    def expire(self) -> None:
        if self.status in LIVE_STATUSES:
            self.status = "expired"
        self.closing = True

    async def drain_handlers(self) -> None:
        self.closing = True
        await workflow.wait_condition(workflow.all_handlers_finished)

    def refusal_of_status(self) -> str:
        return LIVE_ERROR_SESSION_CAPPED if self.status == "capped" else SESSION_CLOSED

    def cap_hit(self) -> CapKind | None:
        return reached_cap(self.caps, self.actions_used, self.cost_usd, workflow.now())

    def count_action(self) -> int:
        index = self.actions_used
        self.actions_used += 1
        if self.status == "open" and self.cap_hit() in {CapKind.actions, CapKind.cost}:
            self.status = "capped"
        return index

    def act_refused(self, error: str) -> LiveActOutput:
        return LiveActOutput(
            index=self.actions_used,
            ok=False,
            observation="",
            url=self.last_url,
            error=error,
            actions_left=actions_left(self.caps, self.actions_used),
            console_errors=[],
        )

    async def perform_act(self, request: LiveActInput) -> LiveActOutput:
        if self.status not in LIVE_STATUSES or not self.session_open:
            return self.act_refused(self.refusal_of_status())
        if self.request.kind != "browser":
            return self.act_refused(BROWSER_ONLY)
        if self.cap_hit() is not None:
            return self.act_refused(LIVE_ERROR_SESSION_CAPPED)
        try:
            action = explore_action_adapter.validate_python(request.action)
        except ValidationError as error:
            problem = error.errors(include_url=False)[0]["msg"]
            return self.act_refused(f"invalid_action: {problem}")
        if isinstance(action, FinishAction):
            return self.act_refused("invalid_action: use the finish update to end the session")
        try:
            result = await self.execute(action)
        except ActivityError as error:
            return self.act_failed(error)
        index = self.count_action() if result.step_id is not None else self.actions_used
        seen = await self.observe(result.snapshot_ref, result.candidate_ids)
        self.observation = seen.text
        self.last_url = result.page_url or self.last_url
        problem_text = result.rejected_reason or result.failure
        return LiveActOutput(
            index=index,
            ok=problem_text is None,
            observation=seen.text,
            url=result.page_url or seen.url,
            error=problem_text,
            actions_left=actions_left(self.caps, self.actions_used),
            console_errors=seen.console_errors,
        )

    def act_failed(self, error: ActivityError) -> LiveActOutput:
        if error_type_of(error) in LOST_SESSION_ERRORS:
            self.session_open = False
            self.status = "failed"
            self.closing = True
            return self.act_refused(f"{SESSION_LOST}: {failure_text(error)}")
        return self.act_refused(failure_text(error))

    async def execute(self, action: ExploreAction) -> ExecuteActionResult:
        if self.session_queue is None or self.browser_session_id is None:
            raise ApplicationError(SESSION_CLOSED, type=SESSION_CLOSED, non_retryable=True)
        timeout = timedelta(seconds=self.step_timeout_seconds * ACTION_TIMEOUT_FACTOR)
        result: ExecuteActionResult = await workflow.execute_activity(
            EXECUTE_ACTION_ACTIVITY,
            ExecuteActionInput(browser_session_id=self.browser_session_id, action=action),
            result_type=ExecuteActionResult,
            task_queue=self.session_queue,
            start_to_close_timeout=timeout + ACTIVITY_MARGIN,
            schedule_to_start_timeout=SESSION_QUEUE_WAIT,
            heartbeat_timeout=DRIVE_HEARTBEAT_TIMEOUT,
            retry_policy=NO_RETRY,
        )
        return result

    async def observe(self, snapshot_ref: str, candidate_ids: list[UUID]) -> ReadObservationResult:
        try:
            return await call_activity(
                READ_LIVE_OBSERVATION,
                ReadObservationInput(snapshot_ref=snapshot_ref, candidate_ids=candidate_ids),
                ReadObservationResult,
                OBSERVE_START_TO_CLOSE,
            )
        except ActivityError as error:
            return ReadObservationResult(
                text=f"(the page could not be read: {failure_text(error)})",
                console_errors=[],
                url=None,
            )

    def turn_refused(self, error: str) -> LiveTurnOutput:
        return LiveTurnOutput(index=self.actions_used, answer="", tools=[], cards=[], error=error)

    async def perform_turn(self, request: LiveTurnInput) -> LiveTurnOutput:
        if self.status not in LIVE_STATUSES:
            return self.turn_refused(self.refusal_of_status())
        if self.request.kind != "chat" or self.sim_session_id is None or self.run_id is None:
            return self.turn_refused(CHAT_ONLY)
        if not request.message.strip() or len(request.message) > SIM_TURN_TEXT_MAX_CHARS:
            limit = SIM_TURN_TEXT_MAX_CHARS
            return self.turn_refused(f"invalid_message: send 1 to {limit} characters")
        if self.cap_hit() is not None:
            return self.turn_refused(LIVE_ERROR_SESSION_CAPPED)
        timeout = timedelta(seconds=self.step_timeout_seconds) + ACTIVITY_MARGIN
        try:
            sent: SendTargetTurnResult = await workflow.execute_activity(
                SEND_TARGET_TURN_ACTIVITY,
                SendTargetTurnInput(
                    run_id=self.run_id,
                    sim_session_id=self.sim_session_id,
                    role=self.request.role,
                    text=request.message,
                ),
                result_type=SendTargetTurnResult,
                start_to_close_timeout=timeout,
                heartbeat_timeout=DRIVE_HEARTBEAT_TIMEOUT,
                retry_policy=NO_RETRY,
            )
        except ActivityError as error:
            index = self.count_action()
            return LiveTurnOutput(
                index=index, answer="", tools=[], cards=[], error=failure_text(error)
            )
        index = self.count_action()
        try:
            read = await call_activity(
                READ_LIVE_TURN, ReadTurnInput(step_id=sent.step_id), ReadTurnResult
            )
        except ActivityError:
            return LiveTurnOutput(
                index=index, answer=sent.reply_text, tools=[], cards=[], error=None
            )
        return LiveTurnOutput(
            index=read.index, answer=sent.reply_text, tools=read.tools, cards=read.cards, error=None
        )

    async def perform_check(self, request: LiveCheckInput) -> LiveCheckOutput:
        if self.request.kind != "chat" or self.sim_session_id is None:
            return check_problem("check_needs_chat_session", CHECK_NEEDS_CHAT)
        if self.status not in LIVE_STATUSES:
            return check_problem(SESSION_CLOSED, "the session is closed")
        if len(request.criteria) > CRITERIA_MAX_COUNT:
            return check_problem(
                "too_many_criteria", f"a check takes at most {CRITERIA_MAX_COUNT} criteria"
            )
        try:
            checked: LiveCheckOutput = await workflow.execute_activity(
                CHECK_LIVE_CHAT,
                CheckLiveChatInput(sim_session_id=self.sim_session_id, criteria=request.criteria),
                result_type=LiveCheckOutput,
                start_to_close_timeout=CHECK_START_TO_CLOSE,
                retry_policy=NO_RETRY,
            )
        except ActivityError as error:
            return check_problem("check_failed", failure_text(error))
        return checked

    async def perform_finish(self, request: LiveFinishInput) -> LiveFinishOutput:
        if self.finished is not None:
            return self.finished
        if self.status not in LIVE_STATUSES:
            ended: FinishStatus = "expired" if self.status == "expired" else "finished"
            return self.finish_output(ended, "none", None, None, [f"the session is {self.status}"])
        capped = self.status == "capped"
        reasons: list[str] = []
        claim_status: ClaimStatus = "none"
        finding_id: UUID | None = None
        scenario_id: UUID | None = None
        candidate_id: UUID | None = None
        try:
            claim = claim_action(request.claim, request.assertion)
        except ClaimError as error:
            claim = None
            reasons.append(str(error))
        if claim is not None:
            claim_status = "not_confirmed"
            if self.request.kind == "browser":
                candidate_id, why = await self.file_claim(claim)
                reasons_with(reasons, why)
            else:
                reasons.append(CHAT_CLAIM_REASON)
        await self.close_session()
        if candidate_id is not None:
            confirmed, finding_id, why = await self.replay(candidate_id)
            claim_status = "confirmed" if confirmed else "not_confirmed"
            reasons_with(reasons, why)
        if request.save_as_scenario:
            scenario_id, why = await self.save_scenario(request)
            reasons_with(reasons, why)
        self.status = "finished"
        output = self.finish_output(
            "capped" if capped else "finished", claim_status, finding_id, scenario_id, reasons
        )
        self.finished = output
        self.closing = True
        self.wake = True
        return output

    def finish_output(
        self,
        status: FinishStatus,
        claim_status: ClaimStatus,
        finding_id: UUID | None,
        scenario_id: UUID | None,
        reasons: list[str],
    ) -> LiveFinishOutput:
        return LiveFinishOutput(
            status=status,
            claim_status=claim_status,
            finding_id=finding_id,
            scenario_id=scenario_id,
            reason="; ".join(reasons) or None,
        )

    async def file_claim(self, claim: FinishAction) -> tuple[UUID | None, str | None]:
        if not self.session_open:
            return None, "the browser session was not open when the claim was made"
        try:
            result = await self.execute(claim)
        except ActivityError as error:
            return None, f"the claim could not be recorded: {failure_text(error)}"
        if result.candidate_ids:
            return result.candidate_ids[0], None
        return None, "the assertion did not hold on the page when the claim was made"

    async def replay(self, candidate_id: UUID) -> tuple[bool, UUID | None, str | None]:
        if self.run_id is None:
            return False, None, "the session has no run to replay in"
        timeout = replay_timeout(self.step_timeout_seconds, self.actions_used)
        try:
            verified: VerifyByReplayResult = await workflow.execute_activity(
                VERIFY_BY_REPLAY_ACTIVITY,
                VerifyByReplayInput(run_id=self.run_id, candidate_id=candidate_id, goal=self.goal),
                result_type=VerifyByReplayResult,
                start_to_close_timeout=timeout,
                heartbeat_timeout=DRIVE_HEARTBEAT_TIMEOUT,
                retry_policy=NO_RETRY,
            )
        except ActivityError as error:
            return False, None, f"the replay could not run: {failure_text(error)}"
        if verified.verified:
            return True, verified.finding_id, None
        return False, None, "the replay did not reproduce the claim"

    async def save_scenario(self, request: LiveFinishInput) -> tuple[UUID | None, str | None]:
        if self.request.kind != "browser":
            return None, CHAT_SAVE_REASON
        if self.run_id is None or self.run_scenario_id is None:
            return None, "the session has no recorded run"
        try:
            exported = await call_activity(
                EXPORT_LIVE_SCENARIO,
                ExportLiveScenarioInput(
                    run_id=self.run_id,
                    run_scenario_id=self.run_scenario_id,
                    session_id=self.request.session_id,
                    role=self.request.role,
                    interface_id=self.interface_id,
                    goal=self.request.goal,
                    title=request.scenario_title,
                    requested_by=self.request.requested_by,
                ),
                ExportLiveScenarioResult,
                EXPORT_START_TO_CLOSE,
            )
        except ActivityError as error:
            return None, f"the scenario could not be saved: {failure_text(error)}"
        return exported.scenario_id, exported.reason

    async def close_session(self) -> None:
        if not self.session_open or self.session_queue is None or self.browser_session_id is None:
            return
        self.session_open = False
        with contextlib.suppress(ActivityError):
            await workflow.execute_activity(
                CLOSE_BROWSER_SESSION_ACTIVITY,
                CloseBrowserSessionInput(browser_session_id=self.browser_session_id),
                result_type=CloseBrowserSessionResult,
                task_queue=self.session_queue,
                start_to_close_timeout=SESSION_CLOSE_START_TO_CLOSE,
                schedule_to_start_timeout=SESSION_QUEUE_WAIT,
                retry_policy=RetryPolicy(maximum_attempts=SESSION_CLOSE_MAX_ATTEMPTS),
            )

    async def shut_down(self, run_status: RunStatus, reason: str | None) -> None:
        if self.settled:
            return
        self.settled = True
        await self.close_session()
        if self.run_id is None or self.run_scenario_id is None:
            return
        scenario_status = (
            RunScenarioStatus.finished
            if run_status is RunStatus.completed
            else RunScenarioStatus.errored
        )
        verdict = uncertain_verdict(LIVE_RECORDED, LIVE_RECORDED_REASON)
        try:
            await call_activity(
                SETTLE_PENDING_CANDIDATES,
                SettlePendingCandidatesInput(run_id=self.run_id, status="discarded"),
                SettlePendingCandidatesResult,
            )
            await call_activity_without_result(
                RECORD_SCENARIO_ATTEMPT,
                RecordScenarioAttemptInput(
                    run_scenario_id=self.run_scenario_id,
                    attempt=0,
                    status=scenario_status,
                    verdict=verdict,
                ),
            )
            await call_activity_without_result(
                FINISH_RUN_SCENARIO,
                FinishRunScenarioInput(
                    run_scenario_id=self.run_scenario_id, status=scenario_status, verdict=verdict
                ),
            )
            await call_activity(
                UPDATE_RUN_STATUS_ACTIVITY,
                UpdateRunStatusInput(run_id=self.run_id, status=run_status, reason=reason),
                UpdateRunStatusResult,
            )
        except ActivityError as error:
            workflow.logger.warning(
                "live_session_run_not_settled", extra={"cause": failure_text(error)}
            )
