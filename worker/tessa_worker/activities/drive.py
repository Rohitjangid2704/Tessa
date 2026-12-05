import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from temporalio import activity

from tessa_api.db.models import RunRow, RunScenarioRow, ScenarioRow
from tessa_api.db.session import SessionFactory
from tessa_api.ids import new_id
from tessa_api.schemas.enums import RunScenarioStatus
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.temporal import (
    DRIVE_SCENARIO_ATTEMPT_ACTIVITY,
    AttemptResult,
    DriveAttemptInput,
)
from tessa_api.services.artifact_store import ArtifactStore
from tessa_api.services.storage import bundle_store_from_settings
from tessa_api.services.vault import vault_from_settings
from tessa_worker.activities.case_rows import PlatformCaseRows
from tessa_worker.activities.drive_ports import AdapterOpener, NoStepHooks, StepHooks
from tessa_worker.activities.run_context import scenario_timeout_seconds
from tessa_worker.checks.contracts import Tier0Evaluator
from tessa_worker.engine.cases import CaseRowSource, drive_case_table
from tessa_worker.engine.contracts import AttemptProgress, AttemptSpec, EngineParts
from tessa_worker.engine.db_sink import (
    LOOP_OWNED_STEP_COLUMNS,
    STEP_TABLE_COLUMNS,
    DbStepSink,
    to_money,
    utc_now,
    validated_step_columns,
)
from tessa_worker.engine.loop import (
    StepFinding,
    compose_attempt_verdict,
    drive_attempt,
    failure_fields,
    redacted,
)
from tessa_worker.event_client import EventBatcher, EventClient
from tessa_worker.settings import WorkerSettings
from tessa_worker.truth.oracle_service import OracleService
from tessa_worker.truth.step_checks import StepChecks
from tessa_worker.verdicts import ATTEMPT_ERRORED, uncertain_verdict

__all__ = [
    "DRIVE_HEARTBEAT_SECONDS",
    "LOOP_OWNED_STEP_COLUMNS",
    "STEP_TABLE_COLUMNS",
    "AttemptProgress",
    "AttemptRun",
    "AttemptSetupError",
    "DriveActivities",
    "LoadedAttempt",
    "StepFinding",
    "compose_attempt_verdict",
    "heartbeating",
    "to_money",
    "utc_now",
    "validated_step_columns",
]

logger = logging.getLogger("tessa_worker.drive")

DRIVE_HEARTBEAT_SECONDS = 2.0


class AttemptSetupError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class LoadedAttempt:
    target_id: UUID
    bundle_id: UUID
    role: str
    interface_id: str
    scenario: ScenarioDoc
    timeout_seconds: int
    scenario_title: str = ""


@contextlib.asynccontextmanager
async def heartbeating(
    interval_seconds: float, details: Callable[[], Mapping[str, int]]
) -> AsyncIterator[None]:
    async def beat() -> None:
        while True:
            activity.heartbeat(details())
            await asyncio.sleep(interval_seconds)

    beating = asyncio.create_task(beat())
    try:
        yield
    finally:
        beating.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beating


class DriveActivities:
    def __init__(
        self,
        settings: WorkerSettings,
        session_factory: SessionFactory,
        events: EventClient,
        adapters: AdapterOpener,
        artifacts: ArtifactStore,
        tier0: Tier0Evaluator,
        hooks: StepHooks | None = None,
        heartbeat_interval_seconds: float = DRIVE_HEARTBEAT_SECONDS,
        case_rows: CaseRowSource | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.events = events
        self.adapters = adapters
        self.artifacts = artifacts
        self.tier0 = tier0
        self.hooks: StepHooks = hooks or NoStepHooks()
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.case_rows = case_rows

    def case_row_source(self) -> CaseRowSource:
        if self.case_rows is None:
            oracles = OracleService(
                self.session_factory, vault_from_settings(self.settings), self.settings
            )
            self.case_rows = PlatformCaseRows(
                self.session_factory,
                bundle_store_from_settings(self.settings),
                StepChecks(self.session_factory, oracles),
            )
        return self.case_rows

    @activity.defn(name=DRIVE_SCENARIO_ATTEMPT_ACTIVITY)
    async def drive_scenario_attempt(self, request: DriveAttemptInput) -> AttemptResult:
        progress = AttemptProgress()
        async with (
            self.events.batcher() as batcher,
            heartbeating(self.heartbeat_interval_seconds, progress.details),
        ):
            attempt = AttemptRun(self, request, batcher, progress)
            return await attempt.execute()


class AttemptRun:
    def __init__(
        self,
        owner: DriveActivities,
        request: DriveAttemptInput,
        batcher: EventBatcher,
        progress: AttemptProgress,
    ) -> None:
        self.owner = owner
        self.request = request
        self.batcher = batcher
        self.progress = progress

    async def execute(self) -> AttemptResult:
        try:
            loaded = await self.load()
        except AttemptSetupError as error:
            return self.setup_failed(str(error))
        except Exception as error:
            logger.error(
                "drive_attempt_failed",
                extra={
                    "run_scenario_id": str(self.request.run_scenario_id),
                    "attempt": self.request.attempt,
                    **failure_fields(error, None),
                },
            )
            return self.setup_failed(f"{type(error).__name__}: {error}")
        session_id = new_id()
        spec = AttemptSpec(
            run_id=self.request.run_id,
            run_scenario_id=self.request.run_scenario_id,
            attempt=self.request.attempt,
            read_only=self.request.read_only,
            target_id=loaded.target_id,
            bundle_id=loaded.bundle_id,
            role=loaded.role,
            interface_id=loaded.interface_id,
            scenario=loaded.scenario,
            scenario_title=loaded.scenario_title,
            timeout_seconds=loaded.timeout_seconds,
            browser_session_id=session_id,
        )
        sink = DbStepSink(
            self.owner.session_factory,
            self.owner.artifacts,
            self.batcher,
            self.request.run_id,
            self.request.run_scenario_id,
            self.request.attempt,
            session_id,
            self.progress,
        )
        parts = EngineParts(
            adapters=self.owner.adapters,
            tier0=self.owner.tier0,
            hooks=self.owner.hooks,
            sink=sink,
        )
        if loaded.scenario.cases is not None:
            return await drive_case_table(spec, parts, self.progress, self.owner.case_row_source())
        return await drive_attempt(spec, parts, self.progress)

    async def load(self) -> LoadedAttempt:
        async with self.owner.session_factory() as session:
            run_scenario = await session.get(RunScenarioRow, self.request.run_scenario_id)
            run = await session.get(RunRow, self.request.run_id)
            if run_scenario is None or run is None:
                raise AttemptSetupError("the run or the run scenario no longer exists")
            scenario = await session.get(ScenarioRow, run_scenario.scenario_id)
            if scenario is None:
                raise AttemptSetupError("the scenario no longer exists")
            if run.target_id is None or run.bundle_id is None:
                raise AttemptSetupError("the run has no target or bundle")
            try:
                document = ScenarioDoc.model_validate(scenario.parsed)
            except ValidationError as error:
                raise AttemptSetupError(
                    f"the scenario document is invalid ({error.error_count()} errors)"
                ) from error
            return LoadedAttempt(
                target_id=run.target_id,
                bundle_id=run.bundle_id,
                role=run_scenario.role,
                interface_id=run_scenario.interface_id,
                scenario=document,
                timeout_seconds=scenario_timeout_seconds(
                    scenario.parsed, self.owner.settings.scenario_timeout_seconds
                ),
                scenario_title=scenario.title,
            )

    def setup_failed(self, reason: str) -> AttemptResult:
        text = redacted(reason, None)
        return AttemptResult(
            status=RunScenarioStatus.errored,
            steps_recorded=self.progress.steps_recorded,
            cost_usd=0.0,
            browser_session_id=None,
            verdict=uncertain_verdict(ATTEMPT_ERRORED, text),
            error=text,
        )
