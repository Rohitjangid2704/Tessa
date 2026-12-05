import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from tessa_api.db.models import (
    BundleRow,
    GoalRow,
    PersonaRow,
    RunRow,
    RunScenarioRow,
    SimSessionRow,
    StepRow,
)
from tessa_api.db.models import Target as TargetRow
from tessa_api.db.session import SessionFactory
from tessa_api.ids import new_id
from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.common import Budget
from tessa_api.schemas.enums import (
    AdapterKind,
    RunKind,
    RunStatus,
    RunTrigger,
    SyntheticFamily,
    TargetTier,
)
from tessa_api.schemas.goals import CRITERIA_MAX_COUNT, GOAL_TITLE_MAX_LENGTH
from tessa_api.schemas.live_temporal import (
    LIVE_ERROR_PRODUCTION_REFUSED,
    LiveCheckOutput,
)
from tessa_api.schemas.scenario import ANONYMOUS_IDENTITY
from tessa_api.schemas.streams import IngestEvent
from tessa_api.schemas.temporal import CheckSimulationInput
from tessa_api.services.artifact_store import ArtifactStore
from tessa_api.services.bundle_intake import latest_valid_bundle
from tessa_api.services.exploration_scenarios import exploration_scenario_request
from tessa_api.services.findings.fingerprint import request_target
from tessa_api.services.hello import zero_run_counters
from tessa_api.services.run_service import initial_config_snapshot, run_created_event
from tessa_api.services.scenario_import import (
    import_authored_scenarios,
    settle_without_dry_runs,
    stored_cell_resolver,
)
from tessa_api.services.simulation_scenarios import (
    placeholder_step,
    select_chat_interface,
    serves_role,
    simulation_key,
    simulation_title,
)
from tessa_api.services.smoke_generator import document_yaml, load_bundle_flows
from tessa_api.services.storage import BundleStore
from tessa_api.services.synthetic_scenarios import (
    SyntheticScenario,
    SyntheticScenarioInvalidError,
    SyntheticScenarioRequest,
    create_synthetic_run_scenario,
    queued_payload,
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
    CHECK_LIVE_CHAT,
    EXPORT_LIVE_SCENARIO,
    PREPARE_LIVE_SESSION,
    READ_LIVE_OBSERVATION,
    READ_LIVE_TURN,
)
from tessa_worker.adapters.browser_session.login import plan_login
from tessa_worker.adapters.browser_session.snapshot import SnapshotNotFoundError, SnapshotStore
from tessa_worker.event_client import EventClient, build_event
from tessa_worker.grading.evidence import redact_json, redact_secrets
from tessa_worker.lab.explore.candidates import load_candidate
from tessa_worker.lab.explore.finding import DETECTOR_BOUNDARY
from tessa_worker.lab.explore.replay import load_recorded_actions
from tessa_worker.lab.live.criteria import (
    CriterionInputError,
    criterion_entry,
    kind_of_entry,
    overall_passed,
    problem_dict,
    result_dict,
)
from tessa_worker.lab.live.observation import observation_of
from tessa_worker.lab.live.scenario_doc import (
    scenario_document,
    scenario_key,
    scenario_path,
    scenario_title,
)
from tessa_worker.lab.simulate.checker import SimulationChecker
from tessa_worker.settings import WorkerSettings

logger = logging.getLogger("tessa_worker.live_session")

LIVE_PERSONA_NAME = "live-session"
LIVE_PERSONA_DESCRIPTION = (
    "The person at the other end of a live chat session: an agent outside Tessa speaks for them."
)
TARGET_NOT_FOUND = "target_not_found"
BUNDLE_MISSING = "bundle_missing"
ROLE_UNKNOWN = "role_unknown"
NO_INTERFACE = "no_interface"
SCENARIO_INVALID = "scenario_invalid"
RUN_LOST = "run_lost"
CRITERION_MALFORMED = "criterion_malformed"
TOO_MANY_CRITERIA = "too_many_criteria"
SNAPSHOT_GONE = "(the page snapshot is no longer stored; read the page again)"
SAVED_NOTE = "The scenario was recorded in a live session and waits for a review"
UNBOUNDED_INDEX = 2**31 - 1
INVARIANTS_ROW = "invariants"
INVARIANTS_CODE = "invariants"
MAX_SERVER_ERRORS = 10
SHOWN_ITEM_CHARS = 100


def refusal(kind: str, message: str) -> ApplicationError:
    return ApplicationError(message, type=kind, non_retryable=True)


def interface_of(manifest: BundleManifest, role: str, kind: str) -> str | None:
    if role != ANONYMOUS_IDENTITY and role not in {item.id for item in manifest.roles}:
        raise refusal(ROLE_UNKNOWN, f"the bundle declares no role {role}")
    if kind == "chat":
        chat = select_chat_interface(manifest, role)
        return None if chat is None else chat.id
    browsers = [item for item in manifest.interfaces if item.kind is AdapterKind.browser]
    served = [item for item in browsers if serves_role(manifest, item.id, role)]
    chosen = served or browsers
    return chosen[0].id if chosen else None


def redacted_items(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    cleaned = [redact_json(dict(item)) for item in items]
    return [item for item in cleaned if isinstance(item, dict)]


def new_live_run(
    target: TargetRow,
    bundle: BundleRow,
    request: PrepareLiveSessionInput,
    workflow_id: str,
    now: datetime,
) -> RunRow:
    return RunRow(
        id=new_id(),
        kind=RunKind.explore if request.kind == "browser" else RunKind.simulate,
        target_id=target.id,
        plan_id=None,
        bundle_id=bundle.id,
        status=RunStatus.running,
        trigger=RunTrigger.agent,
        read_only=False,
        config_snapshot=initial_config_snapshot(bundle).model_dump(mode="json"),
        budget=Budget(max_usd=request.max_cost_usd, max_minutes=request.max_minutes).model_dump(
            mode="json"
        ),
        counters=zero_run_counters().model_dump(mode="json"),
        workflow_id=workflow_id,
        created_by=request.requested_by,
        created_at=now,
        started_at=now,
    )


class LiveSessionActivities:
    def __init__(
        self,
        settings: WorkerSettings,
        session_factory: SessionFactory,
        events: EventClient,
        bundles: BundleStore,
        artifacts: ArtifactStore,
        checker: SimulationChecker,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.events = events
        self.bundles = bundles
        self.snapshots = SnapshotStore(artifacts)
        self.checker = checker

    @activity.defn(name=PREPARE_LIVE_SESSION)
    async def prepare_live_session(
        self, request: PrepareLiveSessionInput
    ) -> PrepareLiveSessionResult:
        workflow_id = activity.info().workflow_id
        if workflow_id is None:
            raise refusal("no_workflow", "a live session starts from a workflow")
        async with self.session_factory() as db:
            existing = await db.scalar(select(RunRow).where(RunRow.workflow_id == workflow_id))
            if existing is not None:
                return await self.result_of_run(db, existing)
            target = await db.get(TargetRow, request.target_id)
            if target is None or target.archived_at is not None:
                raise refusal(TARGET_NOT_FOUND, f"target {request.target_id} is not available")
            if target.tier is TargetTier.production:
                raise refusal(
                    LIVE_ERROR_PRODUCTION_REFUSED,
                    f"{target.name} is a production target: live sessions run on QA targets only",
                )
            bundle = await latest_valid_bundle(db, target.id)
            if bundle is None or bundle.manifest is None:
                raise refusal(BUNDLE_MISSING, f"{target.name} has no valid bundle yet")
            manifest = BundleManifest.model_validate(bundle.manifest)
            interface_id = interface_of(manifest, request.role, request.kind)
            if interface_id is None:
                raise refusal(NO_INTERFACE, f"the bundle has no {request.kind} interface to use")
            run = new_live_run(target, bundle, request, workflow_id, datetime.now(UTC))
            db.add(run)
            await db.flush()
            scenario_request, sim_session_id = await self.stage_scenario(
                db, run, target, manifest, interface_id, request
            )
            try:
                scenario = await create_synthetic_run_scenario(db, scenario_request)
            except SyntheticScenarioInvalidError as error:
                raise refusal(SCENARIO_INVALID, str(error)) from None
            await db.commit()
        await self.events.deliver_all(self.created_events(run, scenario_request, scenario))
        return PrepareLiveSessionResult(
            run_id=run.id,
            run_scenario_id=scenario.run_scenario_id,
            interface_id=interface_id,
            sim_session_id=sim_session_id,
            step_timeout_seconds=self.settings.scenario_timeout_seconds,
        )

    async def stage_scenario(
        self,
        db: AsyncSession,
        run: RunRow,
        target: TargetRow,
        manifest: BundleManifest,
        interface_id: str,
        request: PrepareLiveSessionInput,
    ) -> tuple[SyntheticScenarioRequest, UUID | None]:
        if request.kind == "browser":
            return exploration_scenario_request(run.id, request.role, interface_id), None
        interface = next(item for item in manifest.interfaces if item.id == interface_id)
        persona = await self.live_persona(db, target, request)
        goal = GoalRow(
            id=new_id(),
            target_id=target.id,
            title=request.goal[:GOAL_TITLE_MAX_LENGTH],
            kind=request.goal_kind,
            statement=request.goal,
            success_criteria=[],
            role=request.role,
        )
        db.add(goal)
        await db.flush()
        simulation = SimSessionRow(
            id=new_id(),
            run_id=run.id,
            persona_id=persona.id,
            goal_id=goal.id,
            attempt=0,
            transcript=[],
        )
        db.add(simulation)
        scenario_request = SyntheticScenarioRequest(
            run_id=run.id,
            family=SyntheticFamily.simulation,
            key=simulation_key(persona.id, goal.id, request.role),
            title=simulation_title(persona.name, goal.title, request.role),
            role=request.role,
            interface_id=interface_id,
            attempts=1,
            document={"steps": [placeholder_step(interface)]},
        )
        return scenario_request, simulation.id

    async def live_persona(
        self, db: AsyncSession, target: TargetRow, request: PrepareLiveSessionInput
    ) -> PersonaRow:
        persona = await db.scalar(
            select(PersonaRow).where(
                PersonaRow.target_id == target.id, PersonaRow.name == LIVE_PERSONA_NAME
            )
        )
        if persona is not None:
            return persona
        persona = PersonaRow(
            id=new_id(),
            target_id=target.id,
            name=LIVE_PERSONA_NAME,
            description=LIVE_PERSONA_DESCRIPTION,
            traits={},
            created_by=request.requested_by,
        )
        db.add(persona)
        await db.flush()
        return persona

    def created_events(
        self, run: RunRow, scenario_request: SyntheticScenarioRequest, scenario: SyntheticScenario
    ) -> list[IngestEvent]:
        return [
            run_created_event(run),
            build_event(
                run.id,
                "scenario.queued",
                queued_payload(scenario_request, scenario),
                f"scenario.queued:{scenario.run_scenario_id}",
            ),
        ]

    async def result_of_run(self, db: AsyncSession, run: RunRow) -> PrepareLiveSessionResult:
        scenario = await db.scalar(
            select(RunScenarioRow)
            .where(RunScenarioRow.run_id == run.id)
            .order_by(RunScenarioRow.created_at, RunScenarioRow.id)
            .limit(1)
        )
        if scenario is None:
            raise refusal(RUN_LOST, f"run {run.id} has no scenario")
        sim_session_id = await db.scalar(
            select(SimSessionRow.id).where(SimSessionRow.run_id == run.id).limit(1)
        )
        return PrepareLiveSessionResult(
            run_id=run.id,
            run_scenario_id=scenario.id,
            interface_id=scenario.interface_id,
            sim_session_id=sim_session_id,
            step_timeout_seconds=self.settings.scenario_timeout_seconds,
        )

    @activity.defn(name=READ_LIVE_OBSERVATION)
    async def read_live_observation(self, request: ReadObservationInput) -> ReadObservationResult:
        async with self.session_factory() as db:
            views = [
                await load_candidate(db, candidate_id) for candidate_id in request.candidate_ids
            ]
        detected = [view for view in views if view is not None and view.detector is not None]
        notes = [view.description for view in detected]
        forbidden = [
            f"forbidden page: {view.description}"
            for view in detected
            if view.detector == DETECTOR_BOUNDARY
        ]
        try:
            snapshot = await self.snapshots.load(request.snapshot_ref)
        except SnapshotNotFoundError:
            return ReadObservationResult(
                text=observation_of(SNAPSHOT_GONE, notes), console_errors=forbidden
            )
        failures = [
            f"{failed.status} {request_target(failed.method, failed.url)}"
            for failed in snapshot.failed_requests[:MAX_SERVER_ERRORS]
        ]
        errors = [redact_secrets(error) for error in snapshot.new_console_errors]
        return ReadObservationResult(
            text=observation_of(snapshot.text, notes),
            console_errors=[*errors, *failures, *forbidden],
            url=snapshot.url,
        )

    @activity.defn(name=READ_LIVE_TURN)
    async def read_live_turn(self, request: ReadTurnInput) -> ReadTurnResult:
        async with self.session_factory() as db:
            row = await db.get(StepRow, request.step_id)
            if row is None:
                raise refusal(RUN_LOST, f"step {request.step_id} does not exist")
            return ReadTurnResult(
                index=row.index, tools=redacted_items(row.tools), cards=redacted_items(row.cards)
            )

    @activity.defn(name=CHECK_LIVE_CHAT)
    async def check_live_chat(self, request: CheckLiveChatInput) -> LiveCheckOutput:
        if len(request.criteria) > CRITERIA_MAX_COUNT:
            raise refusal(TOO_MANY_CRITERIA, f"a check takes at most {CRITERIA_MAX_COUNT} items")
        valid: list[tuple[int, str]] = []
        results: list[dict[str, Any]] = []
        for index, item in enumerate(request.criteria):
            try:
                valid.append((index, criterion_entry(item)))
            except CriterionInputError as error:
                shown = str(item)[:SHOWN_ITEM_CHARS]
                results.append(problem_dict(index, shown, CRITERION_MALFORMED, str(error)))
        checked = await self.checker.check_entries(
            CheckSimulationInput(sim_session_id=request.sim_session_id),
            [entry for _, entry in valid],
        )
        for found in checked.entries:
            original = valid[found.index][0]
            kind = kind_of_entry(found.source)
            results.append(result_dict(original, found.source, kind, found.outcome))
        results.sort(key=lambda item: int(item["index"]))
        passed = overall_passed([str(item["status"]) for item in results])
        if checked.invariants is not None:
            results.append(
                result_dict(
                    len(request.criteria), INVARIANTS_ROW, INVARIANTS_CODE, checked.invariants
                )
            )
        return LiveCheckOutput(results=results, passed=passed)

    @activity.defn(name=EXPORT_LIVE_SCENARIO)
    async def export_live_scenario(
        self, request: ExportLiveScenarioInput
    ) -> ExportLiveScenarioResult:
        async with self.session_factory() as db:
            run = await db.get(RunRow, request.run_id)
            bundle = (
                await db.get(BundleRow, run.bundle_id)
                if run is not None and run.bundle_id is not None
                else None
            )
            target = (
                await db.get(TargetRow, run.target_id)
                if run is not None and run.target_id is not None
                else None
            )
            if bundle is None or target is None:
                return ExportLiveScenarioResult(
                    scenario_id=None, reason="the run lost its target or bundle"
                )
            recorded = await load_recorded_actions(db, request.run_scenario_id, UNBOUNDED_INDEX)
            actions = [item.action for item in recorded]
            key = scenario_key(request.session_id)
            login = plan_login(await load_bundle_flows(self.bundles, bundle), request.role)
            document = scenario_document(
                key,
                scenario_title(request.goal, request.title),
                request.role,
                request.interface_id,
                [
                    step.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for step in login.steps
                ],
                actions,
            )
            if len(document["steps"]) == len(login.steps):
                return ExportLiveScenarioResult(
                    scenario_id=None, reason="the session recorded no step a scenario can repeat"
                )
            files = {scenario_path(key): document_yaml(document).encode("utf-8")}
            imported = await import_authored_scenarios(
                db,
                target,
                bundle,
                files,
                request.requested_by,
                stored_cell_resolver(target, bundle),
            )
            settled = await settle_without_dry_runs(db, imported.awaiting_dry_run, SAVED_NOTE)
            await db.commit()
        await self.events.deliver_all([*imported.events, *settled])
        if imported.scenario_ids:
            return ExportLiveScenarioResult(scenario_id=imported.scenario_ids[0], reason=None)
        reason = (
            imported.warnings[0].message if imported.warnings else "the scenario was already saved"
        )
        return ExportLiveScenarioResult(scenario_id=None, reason=reason[:300])
