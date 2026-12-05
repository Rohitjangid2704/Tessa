"""Scenarios over a table of cases.

`drive_cases` wraps `drive_attempt`: it runs the whole scenario once per row of the table, with
`${case.<column>}` filled from the row, and folds the verdicts of the cases into one verdict that
carries the measured rate and the failing cases. The loop itself is not changed; each case gets
its own wrappers around the sink and the hooks:

- the sink stores the steps of case n at index `n * CASE_STEP_INDEX_STRIDE + step index`, because
  the step table is unique on (run scenario, attempt, index) and all cases share one attempt;
- the hooks see the same shifted index, so the gold points they read back belong to the case.

The platform activity and `tessa run` both reach it through `drive_case_table`.
"""

import logging
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from tessa_api.schemas.cases import CASE_STEP_INDEX_STRIDE, MAX_CASE_STEPS, CasesSpec
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import RunScenarioStatus, VerdictStatus
from tessa_api.schemas.measure import FAILING_CASES_SHOWN, CaseFailure, CaseMeasure
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.steps import Tier0Result
from tessa_api.schemas.temporal import AttemptResult
from tessa_api.services.scenario_cases import (
    CASES_BELOW_THRESHOLD,
    CASES_PASSED,
    CASES_TOO_LARGE,
    CASES_UNAVAILABLE,
    NO_CASES,
    CaseSubstitutionError,
    CaseTableError,
    case_row_of,
    parse_case_table,
    shown_case,
    substitute_case,
)
from tessa_worker.activities.drive_ports import (
    OpenedAdapter,
    PreparedStep,
    StepAssessment,
    StepContext,
    StepHooks,
)
from tessa_worker.adapters.base import ProducedArtifact, StepRecord
from tessa_worker.engine.contracts import (
    AttemptProgress,
    AttemptSpec,
    EngineParts,
    RecordedStep,
    StepSink,
)
from tessa_worker.engine.loop import drive_attempt
from tessa_worker.truth.truth_verdicts import (
    OracleStanding,
    oracle_gate_verdict,
    oracle_truncated_verdict,
)
from tessa_worker.verdicts import (
    ATTEMPT_ERRORED,
    SCENARIO_TIMEOUT,
    clip_reason,
    fail_verdict,
    pass_verdict,
    uncertain_verdict,
)

logger = logging.getLogger("tessa_worker.cases")

MAX_CONSECUTIVE_ERRORS = 5


@dataclass(frozen=True, slots=True)
class CaseRows:
    """The rows of a table of cases, or the verdict that says why they are not available."""

    rows: tuple[Mapping[str, str], ...] = ()
    blocked: Verdict | None = None


class CaseRowSource(Protocol):
    async def load(self, spec: AttemptSpec, cases: CasesSpec) -> CaseRows: ...


def unavailable_rows(reason: str) -> CaseRows:
    return CaseRows(blocked=uncertain_verdict(CASES_UNAVAILABLE, reason))


def rows_from_csv(text: str, name: str, limit: int) -> CaseRows:
    try:
        table = parse_case_table(text, limit)
    except CaseTableError as error:
        return unavailable_rows(f"{name}: {error}")
    return CaseRows(rows=table.rows)


def oracle_case_rows(
    name: str,
    standing: OracleStanding,
    rows: Sequence[Mapping[str, JsonValue]],
    truncated: bool,
    limit: int,
) -> CaseRows:
    blocked = oracle_gate_verdict(standing)
    if blocked is None and truncated and len(rows) < limit:
        blocked = oracle_truncated_verdict(name)
    if blocked is not None:
        return CaseRows(blocked=blocked)
    return CaseRows(rows=tuple(case_row_of(row) for row in rows[:limit]))


class CaseSink:
    """The sink of one case: the shared sink with the step index shifted."""

    def __init__(self, inner: StepSink, offset: int) -> None:
        self.inner = inner
        self.offset = offset
        self.started = False
        self.owns_session = False

    @property
    def session_started(self) -> bool:
        return self.started

    @property
    def cost_usd(self) -> float:
        return self.inner.cost_usd

    async def start_session(self, opened: OpenedAdapter, scenario_title: str) -> None:
        if not self.inner.session_started:
            await self.inner.start_session(opened, scenario_title)
            self.owns_session = True
        self.started = True

    async def record_step(
        self,
        index: int,
        record: StepRecord,
        tier0: Tier0Result,
        prepared_columns: Mapping[str, JsonValue],
    ) -> RecordedStep:
        return await self.inner.record_step(index + self.offset, record, tier0, prepared_columns)

    async def apply_assessment(
        self, recorded: RecordedStep, tier0: Tier0Result, assessment: StepAssessment
    ) -> Tier0Result:
        return await self.inner.apply_assessment(recorded, tier0, assessment)

    async def announce_step(
        self, recorded: RecordedStep, record: StepRecord, failure_count: int
    ) -> None:
        await self.inner.announce_step(recorded, record, failure_count)

    async def end_session(self, produced: Sequence[ProducedArtifact]) -> None:
        if self.owns_session:
            await self.inner.end_session(produced)
            return
        for item in produced:
            item.path.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class OffsetHooks:
    inner: StepHooks
    offset: int

    async def before_step(self, context: StepContext) -> PreparedStep:
        return await self.inner.before_step(self.shifted(context))

    async def after_step(
        self, context: StepContext, step_id: UUID, record: StepRecord, tier0: Tier0Result
    ) -> StepAssessment:
        return await self.inner.after_step(self.shifted(context), step_id, record, tier0)

    def shifted(self, context: StepContext) -> StepContext:
        return replace(context, index=context.index + self.offset)


@dataclass(slots=True)
class CaseTally:
    total: int = 0
    passed: int = 0
    failing: list[CaseFailure] = field(default_factory=list)

    def record_pass(self) -> None:
        self.total += 1
        self.passed += 1

    def record_failure(self, position: int, row: Mapping[str, str], reason: str) -> None:
        self.total += 1
        if len(self.failing) < FAILING_CASES_SHOWN:
            self.failing.append(
                CaseFailure(
                    index=position,
                    case=shown_case(row),
                    reason=clip_reason(reason) or "the case did not pass",
                )
            )

    @property
    def rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def measure(self, min_rate: float) -> CaseMeasure:
        return CaseMeasure(
            total=self.total,
            passed=self.passed,
            rate=self.rate,
            min_rate=min_rate,
            failing=list(self.failing),
            failing_total=self.total - self.passed,
        )


def percent(rate: float) -> str:
    return f"{rate * 100:.1f}".removesuffix(".0")


def table_verdict(
    tally: CaseTally, min_rate: float, planned: int, timed_out: bool, timeout_seconds: int
) -> Verdict:
    measure = tally.measure(min_rate)
    summary = (
        f"{tally.passed} of {tally.total} cases passed ({percent(tally.rate)}%); "
        f"the threshold is {percent(min_rate)}%"
    )
    if timed_out:
        verdict = fail_verdict(
            f"the scenario exceeded its timeout of {timeout_seconds} seconds after "
            f"{tally.total} of {planned} cases; {summary}",
            SCENARIO_TIMEOUT,
        )
    elif tally.rate >= min_rate:
        verdict = pass_verdict().model_copy(update={"reason_code": CASES_PASSED, "reason": summary})
    else:
        verdict = fail_verdict(summary, CASES_BELOW_THRESHOLD)
    return verdict.model_copy(update={"measure": measure})


def table_result(
    parts: EngineParts, progress: AttemptProgress, verdict: Verdict, session_id: UUID | None
) -> AttemptResult:
    status = (
        RunScenarioStatus.skipped
        if verdict.status is VerdictStatus.skipped
        else RunScenarioStatus.finished
    )
    return AttemptResult(
        status=status,
        steps_recorded=progress.steps_recorded,
        cost_usd=parts.sink.cost_usd,
        browser_session_id=session_id,
        verdict=verdict,
        error=None,
    )


def case_reason(result: AttemptResult) -> str:
    verdict = result.verdict
    if verdict is None:
        return result.error or "the case produced no verdict"
    return verdict.reason or verdict.reason_code or "the case did not pass"


class CaseTableRun:
    def __init__(
        self,
        spec: AttemptSpec,
        parts: EngineParts,
        progress: AttemptProgress,
        cases: CasesSpec,
        rows: Sequence[Mapping[str, str]],
    ) -> None:
        self.spec = spec
        self.parts = parts
        self.progress = progress
        self.cases = cases
        self.rows = rows
        self.tally = CaseTally()
        self.session_id: UUID | None = None
        self.deadline = time.monotonic() + spec.timeout_seconds
        self.timed_out = False
        self.errors_in_a_row = 0

    async def execute(self) -> AttemptResult:
        for position, row in enumerate(self.rows):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                self.timed_out = True
                break
            stopped = await self.run_case(position, row, remaining)
            if stopped is not None:
                return stopped
            if self.timed_out:
                break
        verdict = table_verdict(
            self.tally,
            self.cases.min_rate,
            len(self.rows),
            self.timed_out,
            self.spec.timeout_seconds,
        )
        return table_result(self.parts, self.progress, verdict, self.session_id)

    async def run_case(
        self, position: int, row: Mapping[str, str], remaining: float
    ) -> AttemptResult | None:
        try:
            scenario = substitute_case(self.spec.scenario, row)
        except CaseSubstitutionError as error:
            self.tally.record_failure(position, row, str(error))
            return None
        result = await self.drive(position, scenario, remaining)
        self.session_id = self.session_id or result.browser_session_id
        verdict = result.verdict
        if result.status is RunScenarioStatus.skipped:
            return result
        if verdict is not None and verdict.reason_code == SCENARIO_TIMEOUT:
            self.timed_out = True
            return None
        if result.status is RunScenarioStatus.errored:
            self.errors_in_a_row += 1
            if self.errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                return self.aborted(result)
        else:
            self.errors_in_a_row = 0
        if verdict is not None and verdict.status is VerdictStatus.pass_:
            self.tally.record_pass()
        else:
            self.tally.record_failure(position, row, case_reason(result))
        return None

    async def drive(self, position: int, scenario: ScenarioDoc, remaining: float) -> AttemptResult:
        offset = position * CASE_STEP_INDEX_STRIDE
        case_spec = replace(
            self.spec, scenario=scenario, timeout_seconds=max(1, math.ceil(remaining))
        )
        case_parts = replace(
            self.parts,
            sink=CaseSink(self.parts.sink, offset),
            hooks=OffsetHooks(self.parts.hooks, offset),
        )
        return await drive_attempt(case_spec, case_parts, self.progress)

    def aborted(self, last: AttemptResult) -> AttemptResult:
        text = clip_reason(
            f"{self.errors_in_a_row} cases in a row errored, so the run stopped; the last "
            f"error was: {last.error or 'no detail'}"
        )
        return last.model_copy(
            update={"verdict": uncertain_verdict(ATTEMPT_ERRORED, text), "error": text}
        )


async def drive_cases(
    spec: AttemptSpec,
    parts: EngineParts,
    progress: AttemptProgress,
    cases_spec: CasesSpec,
    rows: Sequence[Mapping[str, str]],
) -> AttemptResult:
    selected = list(rows[: cases_spec.max])
    if not selected:
        return table_result(
            parts,
            progress,
            uncertain_verdict(NO_CASES, "the table has no cases, so nothing was measured"),
            None,
        )
    steps_in_all = len(selected) * len(spec.scenario.steps)
    if steps_in_all > MAX_CASE_STEPS:
        return table_result(
            parts,
            progress,
            uncertain_verdict(
                CASES_TOO_LARGE,
                f"{len(selected)} cases of {len(spec.scenario.steps)} steps are more than "
                f"{MAX_CASE_STEPS} steps in all",
            ),
            None,
        )
    return await CaseTableRun(spec, parts, progress, cases_spec, selected).execute()


async def drive_case_table(
    spec: AttemptSpec,
    parts: EngineParts,
    progress: AttemptProgress,
    source: CaseRowSource | None,
) -> AttemptResult:
    cases = spec.scenario.cases
    if cases is None:
        raise ValueError("the scenario has no cases section")
    if source is None:
        return table_result(
            parts,
            progress,
            uncertain_verdict(CASES_UNAVAILABLE, "this runner cannot load a table of cases"),
            None,
        )
    try:
        loaded = await source.load(spec, cases)
    except Exception as error:
        logger.error(
            "cases_load_failed",
            extra={
                "run_scenario_id": str(spec.run_scenario_id),
                "error_type": type(error).__name__,
            },
        )
        reason = clip_reason(f"the cases could not be loaded: {type(error).__name__}: {error}")
        return table_result(parts, progress, uncertain_verdict(CASES_UNAVAILABLE, reason), None)
    if loaded.blocked is not None:
        return table_result(parts, progress, loaded.blocked, None)
    return await drive_cases(spec, parts, progress, cases, loaded.rows)
