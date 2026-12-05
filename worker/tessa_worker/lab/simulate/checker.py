import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from temporalio.exceptions import ApplicationError

from tessa_api.db.models import SimSessionRow
from tessa_api.db.session import SessionFactory
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import InvariantPack, VerdictStatus, VerdictTier
from tessa_api.schemas.invariants import InvariantResult
from tessa_api.schemas.oracles import DbCheck
from tessa_api.schemas.sim import SimChecks
from tessa_api.schemas.streams import SimCheckedPayload
from tessa_api.schemas.temporal import (
    CheckSimulationInput,
    CheckSimulationResult,
    EvaluateInvariantsInput,
    InvariantResultBatch,
)
from tessa_api.services.goal_criteria import (
    CriterionProblem,
    DbCriterion,
    JudgeCriterion,
    ParsedCriterion,
    TextCriterion,
    ToolCriterion,
    criterion_problems,
)
from tessa_api.services.smoke_generator import truncated
from tessa_worker.event_client import EventClient, build_event
from tessa_worker.lab.simulate.criteria_checks import judge_outcome, text_outcome, tool_outcome
from tessa_worker.lab.simulate.outcomes import (
    NO_CRITERIA,
    CheckOutcome,
    failed,
    merge_outcomes,
    passed,
    skipped,
    uncertain,
)
from tessa_worker.lab.simulate.session_record import SessionRecord, load_session_record
from tessa_worker.lab.simulate.transcripts import target_replies
from tessa_worker.lab.simulate.verdict import CheckOutcomes, combine_checks
from tessa_worker.truth.step_checks import DbCheckOutcome, StepChecks

logger = logging.getLogger("tessa_worker.simulator.checker")

EvaluateInvariants = Callable[[EvaluateInvariantsInput], Awaitable[InvariantResultBatch]]

NO_TURNS = "sim_no_turns"
TURN_NOT_COMPLETED = "turn_not_completed"
TURNS_COMPLETED = "turns_completed"
CRITERION_MALFORMED = "criterion_malformed"
INVARIANTS_UNAVAILABLE = "invariants_unavailable"
INVARIANTS_HOLD = "invariants_hold"
INVARIANTS_NOT_APPLICABLE = "invariants_not_applicable"
DIALOGUE_NOT_JUDGED = "dialogue_not_judged"
DB_CHECK_PASSED = "db_check_passed"
DB_CHECK_FAILED = "db_check_failed"
DB_CHECK_UNDECIDED = "db_check_undecided"
DB_CHECK_SKIPPED = "db_check_skipped"
NO_END_STATE_CRITERIA = "no_end_state_criteria"
MESSAGE_LIMIT = 200
GOAL_LABEL_PREVIEW = 100


@dataclass(frozen=True, slots=True)
class CheckerDependencies:
    session_factory: SessionFactory
    events: EventClient
    checks: StepChecks
    evaluate_invariants: EvaluateInvariants


@dataclass(frozen=True, slots=True)
class EntryOutcome:
    index: int
    source: str
    outcome: CheckOutcome


@dataclass(frozen=True, slots=True)
class EntriesCheck:
    entries: list[EntryOutcome]
    invariants: CheckOutcome | None


@dataclass(slots=True)
class CriterionRun:
    outcomes: list[CheckOutcome] = field(default_factory=list)
    db_outcomes: list[CheckOutcome] = field(default_factory=list)
    tool_outcomes: list[CheckOutcome] = field(default_factory=list)
    db_checks: list[DbCheck] = field(default_factory=list)


def no_turn_outcomes() -> CheckOutcomes:
    nothing = skipped("the session sent no message to the target", NO_TURNS)
    return CheckOutcomes(
        end_state=nothing,
        calls=uncertain(VerdictTier.code, "the session never reached the target", NO_TURNS),
        invariants=nothing,
        goal=uncertain(VerdictTier.code, "no turn was sent, so no criterion was tested", NO_TURNS),
        dialogue=nothing,
    )


def completion_outcome(record: SessionRecord) -> CheckOutcome:
    broken = next((step for step in record.turn_steps if step.ok is False), None)
    if broken is not None:
        detail = broken.error or "no detail was reported"
        return failed(
            VerdictTier.code,
            f"turn {broken.index + 1} did not complete: {detail}"[:MESSAGE_LIMIT],
            TURN_NOT_COMPLETED,
        )
    if len(record.turn_steps) < record.target_turns:
        return failed(
            VerdictTier.code, "a turn failed before the target answered", TURN_NOT_COMPLETED
        )
    return passed(VerdictTier.code, f"{record.target_turns} turns completed", TURNS_COMPLETED, 1.0)


def invariant_outcome(result: InvariantResult) -> CheckOutcome:
    message = f"{result.invariant_id}: {result.message}"[:MESSAGE_LIMIT]
    match result.status:
        case VerdictStatus.fail:
            return failed(result.tier, message, result.invariant_id)
        case VerdictStatus.uncertain:
            return uncertain(result.tier, message, result.invariant_id, result.confidence)
        case VerdictStatus.pass_:
            return passed(result.tier, message, result.invariant_id, result.confidence)
        case _:
            return skipped(message, result.invariant_id)


def invariants_summary(results: list[InvariantResult]) -> CheckOutcome:
    outcomes = [invariant_outcome(result) for result in results]
    for status in (VerdictStatus.fail, VerdictStatus.uncertain):
        found = next((outcome for outcome in outcomes if outcome.status is status), None)
        if found is not None:
            return found
    holding = [outcome for outcome in outcomes if outcome.status is VerdictStatus.pass_]
    if not holding:
        return skipped("no invariant applied to the session", INVARIANTS_NOT_APPLICABLE)
    return passed(VerdictTier.code, f"{len(holding)} invariants hold", INVARIANTS_HOLD, 1.0)


def failing_db_check(checks: list[DbCheck]) -> str | None:
    broken = next((check for check in checks if check.status is not VerdictStatus.pass_), None)
    if broken is None:
        return None
    return f"{broken.name}: expected {broken.expected}, got {broken.actual}"


def db_outcome(criterion: DbCriterion, result: DbCheckOutcome) -> CheckOutcome:
    oracle = criterion.check.oracle
    verdict = result.verdict
    detail = verdict.reason or failing_db_check(result.db_checks) or "no detail was reported"
    message = f"oracle {oracle}: {detail}"[:MESSAGE_LIMIT]
    match verdict.status:
        case VerdictStatus.pass_:
            return passed(
                VerdictTier.code,
                f"oracle {oracle} matches the expectation",
                DB_CHECK_PASSED,
                1.0,
            )
        case VerdictStatus.fail:
            return failed(VerdictTier.code, message, DB_CHECK_FAILED)
        case VerdictStatus.skipped:
            return skipped(message, DB_CHECK_SKIPPED)
        case _:
            return uncertain(VerdictTier.code, message, DB_CHECK_UNDECIDED)


def malformed_outcome(problem: CriterionProblem, source: str) -> CheckOutcome:
    return uncertain(
        VerdictTier.code,
        f"the criterion {truncated(source, GOAL_LABEL_PREVIEW)!r} is malformed: {problem.message}",
        CRITERION_MALFORMED,
    )


def goal_problem_outcomes(
    problems: list[CriterionProblem], criteria: list[str]
) -> list[CheckOutcome]:
    return [malformed_outcome(problem, criteria[problem.index]) for problem in problems]


def no_turn_entries(entries: Sequence[str]) -> list[EntryOutcome]:
    outcome = uncertain(VerdictTier.code, "no message was sent to the target yet", NO_TURNS)
    return [EntryOutcome(index, source, outcome) for index, source in enumerate(entries)]


class SimulationChecker:
    def __init__(self, dependencies: CheckerDependencies) -> None:
        self.dependencies = dependencies

    async def check(self, request: CheckSimulationInput) -> CheckSimulationResult:
        record = await load_session_record(
            self.dependencies.session_factory, request.sim_session_id
        )
        outcomes = no_turn_outcomes() if record.target_turns == 0 else await self.evaluate(record)
        verdict = combine_checks(outcomes)
        checks = outcomes.statuses()
        await self.persist(record, checks, verdict)
        return CheckSimulationResult(
            cost_usd=0.0, input_tokens=0, output_tokens=0, checks=checks, verdict=verdict
        )

    async def check_entries(
        self, request: CheckSimulationInput, entries: Sequence[str]
    ) -> EntriesCheck:
        record = await load_session_record(
            self.dependencies.session_factory, request.sim_session_id
        )
        if record.target_turns == 0:
            return EntriesCheck(no_turn_entries(entries), None)
        parsed, problems = criterion_problems(entries)
        run = await self.run_criteria(record, parsed)
        broken = {problem.index: problem for problem in problems}
        decided = iter(run.outcomes)
        found = [
            EntryOutcome(
                index,
                source,
                malformed_outcome(broken[index], source) if index in broken else next(decided),
            )
            for index, source in enumerate(entries)
        ]
        return EntriesCheck(found, await self.invariants_outcome(record))

    async def evaluate(self, record: SessionRecord) -> CheckOutcomes:
        parsed, problems = criterion_problems(record.criteria)
        invariants = await self.invariants_outcome(record)
        run = await self.run_criteria(record, parsed)
        run.outcomes.extend(goal_problem_outcomes(problems, list(record.criteria)))
        completion = completion_outcome(record)
        calls = merge_outcomes([completion, *run.tool_outcomes], completion)
        return CheckOutcomes(
            end_state=merge_outcomes(
                run.db_outcomes,
                skipped("the goal declares no db: criterion", NO_END_STATE_CRITERIA),
            ),
            calls=calls,
            invariants=invariants,
            goal=merge_outcomes(
                run.outcomes,
                uncertain(VerdictTier.code, "the goal declares no success criteria", NO_CRITERIA),
            ),
            dialogue=skipped(
                "the dialogue is not judged: Tessa's models only judge through the grading ladder",
                DIALOGUE_NOT_JUDGED,
            ),
        )

    async def invariants_outcome(self, record: SessionRecord) -> CheckOutcome:
        try:
            batch = await self.dependencies.evaluate_invariants(
                EvaluateInvariantsInput(
                    run_id=record.run_id,
                    run_scenario_id=record.run_scenario_id,
                    attempt=record.attempt,
                    pack_ids=list(InvariantPack),
                )
            )
        except ApplicationError as error:
            return uncertain(
                VerdictTier.code,
                f"the invariants could not be evaluated: {error}"[:MESSAGE_LIMIT],
                INVARIANTS_UNAVAILABLE,
            )
        return invariants_summary(batch.results)

    async def run_criteria(
        self, record: SessionRecord, parsed: list[ParsedCriterion]
    ) -> CriterionRun:
        run = CriterionRun()
        replies = target_replies(record.transcript)
        tools = [tool for step in record.turn_steps for tool in step.tools]
        for criterion in parsed:
            match criterion:
                case TextCriterion():
                    run.outcomes.append(text_outcome(criterion, replies))
                case ToolCriterion():
                    outcome = tool_outcome(criterion, tools)
                    run.tool_outcomes.append(outcome)
                    run.outcomes.append(outcome)
                case DbCriterion():
                    await self.run_db(record, criterion, run)
                case JudgeCriterion():
                    run.outcomes.append(judge_outcome())
        await self.store_db_checks(record, run.db_checks)
        return run

    async def run_db(
        self, record: SessionRecord, criterion: DbCriterion, run: CriterionRun
    ) -> None:
        scope = await self.dependencies.checks.load_scope(record.run_id, record.run_scenario_id)
        result = await self.dependencies.checks.check_db(scope, criterion.check, {})
        outcome = db_outcome(criterion, result)
        run.db_checks.extend(result.db_checks)
        run.db_outcomes.append(outcome)
        run.outcomes.append(outcome)

    async def store_db_checks(self, record: SessionRecord, checks: list[DbCheck]) -> None:
        if checks and record.turn_steps:
            await self.dependencies.checks.store_db_checks(record.turn_steps[-1].step_id, checks)

    async def persist(self, record: SessionRecord, checks: SimChecks, verdict: Verdict) -> None:
        async with self.dependencies.session_factory() as session:
            row = await session.get(SimSessionRow, record.sim_session_id, with_for_update=True)
            if row is None:
                return
            row.checks = checks.model_dump(mode="json")
            row.verdict = verdict.model_dump(mode="json")
            await session.commit()
        await self.dependencies.events.deliver(
            [
                build_event(
                    record.run_id,
                    "sim.checked",
                    SimCheckedPayload(
                        sim_session_id=record.sim_session_id, checks=checks, verdict=verdict
                    ),
                    f"sim.checked:{record.sim_session_id}",
                )
            ]
        )
