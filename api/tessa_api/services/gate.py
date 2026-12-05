import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import (
    FindingOccurrenceRow,
    FindingRow,
    RunRow,
    RunScenarioRow,
    ScenarioRow,
    ScheduleRow,
)
from tessa_api.errors import ApiError
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import (
    FindingClass,
    FindingStatus,
    RunScenarioStatus,
    RunStatus,
    Severity,
    VerdictStatus,
)
from tessa_api.schemas.gate import DEFAULT_GATE_POLICY, GatePolicy
from tessa_api.schemas.gate_decision import (
    GATE_EXIT_FAIL,
    GATE_EXIT_PASS,
    GATE_EXIT_UNCERTAIN,
    GateDecision,
    GateItem,
    GateStatus,
)
from tessa_api.services.findings.queries import (
    FindingFilters,
    finding_conditions,
    waiver_name,
    waiver_user_ids,
)
from tessa_api.services.findings.severity import BASE_SEVERITY, SEVERITY_RANK
from tessa_api.services.gate_policy import effective_policy, waiver_is_valid
from tessa_api.services.question_answers import user_names
from tessa_api.services.run_views import TERMINAL_RUN_STATUSES, get_run_row
from tessa_api.services.shadow import shadowed_scenario_ids, target_in_shadow

SCORED_VERDICTS: Final = frozenset(
    {VerdictStatus.pass_, VerdictStatus.fail, VerdictStatus.flaky, VerdictStatus.uncertain}
)
FAILING_VERDICTS: Final = frozenset({VerdictStatus.fail, VerdictStatus.flaky})
IGNORED_VERDICTS: Final = frozenset({VerdictStatus.pass_, VerdictStatus.skipped})
EXIT_CODES: Final = {
    GateStatus.pass_: GATE_EXIT_PASS,
    GateStatus.fail: GATE_EXIT_FAIL,
    GateStatus.uncertain: GATE_EXIT_UNCERTAIN,
}
UNSCORED_SEVERITY_RANK: Final = -1
GAP_REASON_MAX_LENGTH: Final = 200
RUN_ITEM_TITLE: Final = "The run"


@dataclass(frozen=True, slots=True)
class Failure:
    finding_id: uuid.UUID | None
    scenario_id: uuid.UUID | None
    scenario_ids: frozenset[uuid.UUID]
    run_scenario_ids: tuple[uuid.UUID, ...]
    title: str
    finding_class: FindingClass
    severity: Severity
    status: FindingStatus | None
    known_gap_reason: str | None
    waiver_expires_at: datetime | None
    waiver_by_name: str | None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioVerdict:
    run_scenario_id: uuid.UUID
    scenario_id: uuid.UUID
    title: str
    status: VerdictStatus | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class GateInputs:
    run_id: uuid.UUID
    run_status: RunStatus
    scored: int
    findings: tuple[Failure, ...]
    scenarios: tuple[ScenarioVerdict, ...]
    shadowed_scenario_ids: frozenset[uuid.UUID]
    target_in_shadow: bool
    policy: GatePolicy


@dataclass(slots=True)
class Lanes:
    blocked: list[GateItem] = field(default_factory=list)
    advisory: list[GateItem] = field(default_factory=list)
    waived: list[GateItem] = field(default_factory=list)
    shadowed: list[GateItem] = field(default_factory=list)
    uncertain: list[GateItem] = field(default_factory=list)


def run_not_finished() -> ApiError:
    message = "The gate decision exists once the run has finished"
    return ApiError(409, "run_not_finished", message)


def words(value: object) -> str:
    return f"{value}".replace("_", " ")


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def day_of(moment: datetime) -> str:
    return moment.astimezone(UTC).date().isoformat()


def with_note(note: str | None, reason: str) -> str:
    return reason if note is None else f"{note}; {reason}"


def policy_verdict(failure: Failure, policy: GatePolicy) -> tuple[bool, str]:
    label = words(failure.finding_class)
    if failure.finding_class not in policy.block_classes:
        return False, f"{label} findings only advise under the policy"
    if SEVERITY_RANK[failure.severity] < SEVERITY_RANK[policy.block_min_severity]:
        return False, (
            f"{failure.severity} severity is below the blocking minimum of "
            f"{policy.block_min_severity}"
        )
    return True, f"a {label} finding at {failure.severity} severity blocks under the policy"


def expired_waiver_note(failure: Failure) -> str | None:
    if failure.status is not FindingStatus.known_gap:
        return None
    if failure.waiver_expires_at is None:
        return "the known gap has no waiver date"
    return f"waiver expired on {day_of(failure.waiver_expires_at)}"


def waived_reason(failure: Failure) -> str:
    expires = failure.waiver_expires_at
    until = "" if expires is None else f" until {day_of(expires)}"
    gap = failure.known_gap_reason
    detail = f": {gap[:GAP_REASON_MAX_LENGTH]}" if gap else ""
    return f"known gap, waived{until}{detail}"


def item_of(failure: Failure, reason: str, waived: bool = False) -> GateItem:
    return GateItem(
        scenario_id=failure.scenario_id,
        run_scenario_id=failure.run_scenario_ids[0] if failure.run_scenario_ids else None,
        finding_id=failure.finding_id,
        title=failure.title,
        finding_class=failure.finding_class,
        severity=failure.severity,
        reason=reason,
        waived_until=failure.waiver_expires_at if waived else None,
        waived_by=failure.waiver_by_name if waived else None,
    )


def run_item(reason: str) -> GateItem:
    return GateItem(
        scenario_id=None,
        run_scenario_id=None,
        finding_id=None,
        title=RUN_ITEM_TITLE,
        finding_class=None,
        severity=None,
        reason=reason,
        waived_until=None,
        waived_by=None,
    )


def in_shadow(scenario_ids: frozenset[uuid.UUID], inputs: GateInputs) -> str | None:
    if inputs.target_in_shadow:
        return "the target is in shadow"
    if scenario_ids and scenario_ids <= inputs.shadowed_scenario_ids:
        return "the scenario is in shadow"
    return None


def place_failure(lanes: Lanes, failure: Failure, inputs: GateInputs, now: datetime) -> None:
    shadow = in_shadow(failure.scenario_ids, inputs)
    if shadow is not None:
        reason = f"{shadow}, so it is reported and does not count for the gate"
        lanes.shadowed.append(item_of(failure, with_note(failure.note, reason)))
        return
    if failure.status is FindingStatus.known_gap and waiver_is_valid(
        failure.waiver_expires_at, now
    ):
        reason = with_note(failure.note, waived_reason(failure))
        lanes.waived.append(item_of(failure, reason, waived=True))
        return
    if failure.status is FindingStatus.dismissed:
        lanes.advisory.append(item_of(failure, "a person dismissed the finding"))
        return
    blocks, reason = policy_verdict(failure, inputs.policy)
    expired = expired_waiver_note(failure)
    full = reason if expired is None else f"{expired}; {reason}"
    target = lanes.blocked if blocks else lanes.advisory
    target.append(item_of(failure, with_note(failure.note, full)))


def place_uncertain(lanes: Lanes, scenario: ScenarioVerdict, inputs: GateInputs) -> None:
    detail = scenario.reason or (
        "the scenario could not finish" if scenario.status is None else "the verdict is uncertain"
    )
    item = GateItem(
        scenario_id=scenario.scenario_id,
        run_scenario_id=scenario.run_scenario_id,
        finding_id=None,
        title=scenario.title,
        finding_class=None,
        severity=None,
        reason=detail,
        waived_until=None,
        waived_by=None,
    )
    shadow = in_shadow(frozenset({scenario.scenario_id}), inputs)
    if shadow is None:
        lanes.uncertain.append(item)
        return
    reason = f"{shadow}, so it is reported and does not count for the gate: {detail}"
    lanes.shadowed.append(item.model_copy(update={"reason": reason}))


def scenario_failure(scenario: ScenarioVerdict) -> Failure:
    finding_class = (
        FindingClass.flaky if scenario.status is VerdictStatus.flaky else FindingClass.wrong_result
    )
    return Failure(
        finding_id=None,
        scenario_id=scenario.scenario_id,
        scenario_ids=frozenset({scenario.scenario_id}),
        run_scenario_ids=(scenario.run_scenario_id,),
        title=scenario.title,
        finding_class=finding_class,
        severity=BASE_SEVERITY[finding_class],
        status=None,
        known_gap_reason=None,
        waiver_expires_at=None,
        waiver_by_name=None,
        note="no finding is recorded for this scenario yet",
    )


def place_run_level(lanes: Lanes, inputs: GateInputs) -> None:
    match inputs.run_status:
        case RunStatus.failed:
            lanes.blocked.append(run_item("the run failed before it could finish"))
        case RunStatus.canceled:
            lanes.uncertain.append(run_item("the run was canceled before it finished"))
        case RunStatus.budget_exceeded:
            lanes.uncertain.append(run_item("the run stopped when its budget ran out"))
        case _ if inputs.scored == 0:
            lanes.uncertain.append(run_item("no scenario gave a verdict"))


def sort_key(item: GateItem) -> tuple[int, str]:
    rank = UNSCORED_SEVERITY_RANK if item.severity is None else SEVERITY_RANK[item.severity]
    return -rank, item.title


def summarize(status: GateStatus, lanes: Lanes) -> str:
    counts = [
        (len(lanes.advisory), "advisory"),
        (len(lanes.waived), "waived"),
        (len(lanes.shadowed), "in shadow"),
    ]
    if status is not GateStatus.uncertain:
        counts.append((len(lanes.uncertain), "uncertain"))
    extras = [f"{count} {name}" for count, name in counts if count]
    if status is GateStatus.fail:
        head = f"The gate fails with {plural(len(lanes.blocked), 'blocking item')}"
    elif status is GateStatus.uncertain:
        undecided = plural(len(lanes.uncertain), "undecided verdict")
        head = f"The gate is uncertain with {undecided}"
    else:
        head = "The gate passes"
    return f"{head} ({', '.join(extras)})." if extras else f"{head}."


def compose_decision(inputs: GateInputs, now: datetime) -> GateDecision:
    lanes = Lanes()
    covered = {rs_id for failure in inputs.findings for rs_id in failure.run_scenario_ids}
    failures = list(inputs.findings)
    for scenario in inputs.scenarios:
        if scenario.run_scenario_id in covered:
            continue
        if scenario.status in FAILING_VERDICTS:
            failures.append(scenario_failure(scenario))
        else:
            place_uncertain(lanes, scenario, inputs)
    for failure in failures:
        place_failure(lanes, failure, inputs, now)
    place_run_level(lanes, inputs)
    for items in (lanes.blocked, lanes.advisory, lanes.waived, lanes.shadowed, lanes.uncertain):
        items.sort(key=sort_key)
    if lanes.blocked:
        status = GateStatus.fail
    elif lanes.uncertain and inputs.policy.block_uncertain:
        status = GateStatus.uncertain
    else:
        status = GateStatus.pass_
    return GateDecision(
        run_id=inputs.run_id,
        status=status,
        exit_code=EXIT_CODES[status],
        blocked=lanes.blocked,
        advisory=lanes.advisory,
        waived=lanes.waived,
        shadowed=lanes.shadowed,
        uncertain=lanes.uncertain,
        policy=inputs.policy,
        summary=summarize(status, lanes),
    )


async def load_policy(session: AsyncSession, row: RunRow) -> GatePolicy:
    raw_schedule_id = row.config_snapshot.get("schedule_id")
    if raw_schedule_id is None:
        return DEFAULT_GATE_POLICY
    try:
        schedule_id = uuid.UUID(str(raw_schedule_id))
    except ValueError:
        return DEFAULT_GATE_POLICY
    raw = await session.scalar(select(ScheduleRow.policy).where(ScheduleRow.id == schedule_id))
    return effective_policy(raw)


def scenario_verdict_of(row: RunScenarioRow, title: str) -> ScenarioVerdict | None:
    if row.verdict is None:
        errored = row.status is RunScenarioStatus.errored
        return ScenarioVerdict(row.id, row.scenario_id, title, None, None) if errored else None
    verdict = Verdict.model_validate(row.verdict)
    return ScenarioVerdict(row.id, row.scenario_id, title, verdict.status, verdict.reason)


@dataclass(frozen=True, slots=True)
class LoadedScenarios:
    scored: int
    open_verdicts: tuple[ScenarioVerdict, ...]
    scenario_of: dict[uuid.UUID, uuid.UUID]


async def load_scenarios(session: AsyncSession, run_id: uuid.UUID) -> LoadedScenarios:
    result = await session.execute(
        select(RunScenarioRow, ScenarioRow.title)
        .join(ScenarioRow, ScenarioRow.id == RunScenarioRow.scenario_id)
        .where(RunScenarioRow.run_id == run_id)
        .order_by(RunScenarioRow.created_at, RunScenarioRow.id)
    )
    scored = 0
    open_verdicts: list[ScenarioVerdict] = []
    scenario_of: dict[uuid.UUID, uuid.UUID] = {}
    for row, title in result.all():
        scenario_of[row.id] = row.scenario_id
        verdict = scenario_verdict_of(row, title)
        if verdict is None:
            continue
        status = verdict.status
        if status is not None and status in SCORED_VERDICTS:
            scored += 1
        if status not in IGNORED_VERDICTS:
            open_verdicts.append(verdict)
    return LoadedScenarios(scored, tuple(open_verdicts), scenario_of)


async def load_failures(
    session: AsyncSession, run_id: uuid.UUID, scenario_of: dict[uuid.UUID, uuid.UUID]
) -> tuple[Failure, ...]:
    rows = list(
        await session.scalars(
            select(FindingRow)
            .where(and_(*finding_conditions(FindingFilters(run_id=run_id))))
            .order_by(FindingRow.id)
        )
    )
    names = await user_names(session, waiver_user_ids(rows))
    occurrences = await session.execute(
        select(FindingOccurrenceRow.finding_id, FindingOccurrenceRow.run_scenario_id)
        .where(
            FindingOccurrenceRow.run_id == run_id,
            FindingOccurrenceRow.run_scenario_id.is_not(None),
        )
        .order_by(FindingOccurrenceRow.seen_at, FindingOccurrenceRow.id)
    )
    seen: dict[uuid.UUID, list[uuid.UUID]] = {}
    for finding_id, run_scenario_id in occurrences.all():
        ordered = seen.setdefault(finding_id, [])
        if run_scenario_id is not None and run_scenario_id not in ordered:
            ordered.append(run_scenario_id)
    failures: list[Failure] = []
    for finding in rows:
        run_scenarios = tuple(seen.get(finding.id, ()))
        scenario_ids = frozenset(scenario_of[rs] for rs in run_scenarios if rs in scenario_of)
        if not scenario_ids and finding.scenario_id is not None:
            scenario_ids = frozenset({finding.scenario_id})
        failures.append(
            Failure(
                finding_id=finding.id,
                scenario_id=finding.scenario_id,
                scenario_ids=scenario_ids,
                run_scenario_ids=run_scenarios,
                title=finding.title,
                finding_class=finding.class_,
                severity=finding.severity,
                status=finding.status,
                known_gap_reason=finding.known_gap_reason,
                waiver_expires_at=finding.waiver_expires_at,
                waiver_by_name=waiver_name(finding, names),
            )
        )
    return tuple(failures)


def scenario_ids_in_play(
    verdicts: Sequence[ScenarioVerdict], failures: Sequence[Failure]
) -> set[uuid.UUID]:
    ids = {verdict.scenario_id for verdict in verdicts}
    for failure in failures:
        ids |= failure.scenario_ids
    return ids


async def load_inputs(session: AsyncSession, row: RunRow) -> GateInputs:
    loaded = await load_scenarios(session, row.id)
    failures = await load_failures(session, row.id, loaded.scenario_of)
    in_play = scenario_ids_in_play(loaded.open_verdicts, failures)
    shadowed = await shadowed_scenario_ids(session, in_play) if in_play else set()
    return GateInputs(
        run_id=row.id,
        run_status=row.status,
        scored=loaded.scored,
        findings=failures,
        scenarios=loaded.open_verdicts,
        shadowed_scenario_ids=frozenset(shadowed),
        target_in_shadow=(
            row.target_id is not None and await target_in_shadow(session, row.target_id)
        ),
        policy=await load_policy(session, row),
    )


async def decide_gate(session: AsyncSession, run_id: uuid.UUID) -> GateDecision:
    row = await get_run_row(session, run_id)
    if row.status not in TERMINAL_RUN_STATUSES:
        raise run_not_finished()
    return compose_decision(await load_inputs(session, row), datetime.now(UTC))
