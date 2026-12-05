from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import uuid4

from pydantic import JsonValue

from tessa_api.schemas.cases import CasesSpec
from tessa_api.schemas.enums import (
    OracleApproval,
    OracleResultStatus,
    RunScenarioStatus,
    SkipReason,
    VerdictStatus,
)
from tessa_api.schemas.scenario import HttpStep, ScenarioDoc, ScenarioStep
from tessa_api.schemas.steps import Tier0Result
from tessa_api.schemas.temporal import AttemptResult
from tessa_api.services.scenario_cases import (
    CASES_BELOW_THRESHOLD,
    CASES_PASSED,
    CASES_UNAVAILABLE,
    NO_CASES,
)
from tessa_worker.activities.drive_ports import (
    NoStepHooks,
    OpenedAdapter,
    StepAssessment,
    StepHooks,
)
from tessa_worker.adapters.base import ProducedArtifact, StepRecord
from tessa_worker.checks.tier0 import evaluate_tier0
from tessa_worker.engine.cases import (
    CaseRows,
    drive_case_table,
    drive_cases,
    oracle_case_rows,
    percent,
    rows_from_csv,
)
from tessa_worker.engine.contracts import AttemptProgress, AttemptSpec, EngineParts, RecordedStep
from tessa_worker.truth.truth_verdicts import OracleStanding
from tessa_worker.verdicts import ATTEMPT_ERRORED, skipped_verdict
from tests.runs.drive_support import FakeAdapter, FakeOpener, RecordingHooks, http_record

Row = Mapping[str, str]
FAILING_ID = "3"


@dataclass
class MemorySink:
    session_started: bool = False
    cost_usd: float = 0.0
    indexes: list[int] = field(default_factory=list)

    async def start_session(self, opened: OpenedAdapter, scenario_title: str) -> None:
        self.session_started = True

    async def record_step(
        self,
        index: int,
        record: StepRecord,
        tier0: Tier0Result,
        prepared_columns: Mapping[str, JsonValue],
    ) -> RecordedStep:
        self.indexes.append(index)
        return RecordedStep(step_id=uuid4(), index=index, screenshots=0)

    async def apply_assessment(
        self, recorded: RecordedStep, tier0: Tier0Result, assessment: StepAssessment
    ) -> Tier0Result:
        return tier0

    async def announce_step(
        self, recorded: RecordedStep, record: StepRecord, failure_count: int
    ) -> None:
        return None

    async def end_session(self, produced: Sequence[ProducedArtifact]) -> None:
        return None


@dataclass
class FixedSource:
    rows: CaseRows

    async def load(self, spec: AttemptSpec, cases: CasesSpec) -> CaseRows:
        return self.rows


def scenario_doc(min_rate: float, max_cases: int = 500) -> ScenarioDoc:
    return ScenarioDoc.model_validate(
        {
            "schema_version": 1,
            "title": "Classify",
            "family": "demo",
            "role": "staff",
            "interface_id": "chat",
            "cases": {
                "from": {"seed_file": "seeds/cases.csv"},
                "max": max_cases,
                "min_rate": min_rate,
            },
            "steps": [
                {
                    "adapter": "http",
                    "request": {"method": "GET", "path": "/items/${case.id}"},
                    "expect": {"status": 200},
                }
            ],
        }
    )


def make_spec(doc: ScenarioDoc, timeout_seconds: int = 60) -> AttemptSpec:
    return AttemptSpec(
        run_id=uuid4(),
        run_scenario_id=uuid4(),
        attempt=0,
        read_only=False,
        target_id=uuid4(),
        bundle_id=uuid4(),
        role="staff",
        interface_id="chat",
        scenario=doc,
        scenario_title=doc.title,
        timeout_seconds=timeout_seconds,
        browser_session_id=uuid4(),
    )


async def classify(step: ScenarioStep, index: int) -> StepRecord:
    assert isinstance(step, HttpStep)
    path = step.request.path
    status = 500 if path.endswith(f"/{FAILING_ID}") else 200
    return http_record(label=f"GET {path}", status=status)


def four_rows() -> list[Row]:
    return [{"id": str(number)} for number in range(1, 5)]


@dataclass
class Rig:
    sink: MemorySink = field(default_factory=MemorySink)
    opener: FakeOpener = field(default_factory=lambda: FakeOpener(FakeAdapter(script=classify)))
    hooks: StepHooks = field(default_factory=NoStepHooks)
    progress: AttemptProgress = field(default_factory=AttemptProgress)

    def parts(self) -> EngineParts:
        return EngineParts(
            adapters=self.opener, tier0=evaluate_tier0, hooks=self.hooks, sink=self.sink
        )

    async def run(
        self, min_rate: float, rows: Sequence[Row], max_cases: int = 500
    ) -> AttemptResult:
        doc = scenario_doc(min_rate, max_cases)
        assert doc.cases is not None
        return await drive_cases(make_spec(doc), self.parts(), self.progress, doc.cases, rows)


async def test_three_of_four_cases_pass_a_threshold_of_75_percent() -> None:
    result = await Rig().run(0.75, four_rows())
    verdict = result.verdict
    assert result.status is RunScenarioStatus.finished
    assert verdict is not None
    assert verdict.status is VerdictStatus.pass_
    assert verdict.reason_code == CASES_PASSED
    assert verdict.reason == "3 of 4 cases passed (75%); the threshold is 75%"
    measure = verdict.measure
    assert measure is not None
    assert (measure.total, measure.passed, measure.rate, measure.min_rate) == (4, 3, 0.75, 0.75)
    assert measure.failing_total == 1
    assert [(item.index, item.case) for item in measure.failing] == [(2, {"id": FAILING_ID})]
    assert "step 1" in measure.failing[0].reason


async def test_the_same_cases_fail_a_threshold_of_90_percent() -> None:
    result = await Rig().run(0.9, four_rows())
    verdict = result.verdict
    assert verdict is not None
    assert verdict.status is VerdictStatus.fail
    assert verdict.reason_code == CASES_BELOW_THRESHOLD
    assert verdict.reason == "3 of 4 cases passed (75%); the threshold is 90%"
    assert verdict.measure is not None
    assert verdict.measure.min_rate == 0.9


async def test_every_case_stores_its_steps_at_its_own_index_offset() -> None:
    rig = Rig(hooks=RecordingHooks())
    result = await rig.run(0.75, four_rows())
    assert rig.sink.indexes == [0, 1000, 2000, 3000]
    assert isinstance(rig.hooks, RecordingHooks)
    assert rig.hooks.before == [0, 1000, 2000, 3000]
    assert rig.hooks.after == [0, 1000, 2000, 3000]
    assert result.steps_recorded == 4
    assert len(rig.opener.requests) == 4


async def test_each_case_runs_the_steps_with_its_own_values() -> None:
    rig = Rig()
    await rig.run(0.75, four_rows())
    paths = [step.request.path for step in rig.opener.adapter.driven if isinstance(step, HttpStep)]
    assert paths == ["/items/1", "/items/2", "/items/3", "/items/4"]


async def test_no_cases_is_uncertain_and_opens_nothing() -> None:
    rig = Rig()
    result = await rig.run(0.5, [])
    assert result.status is RunScenarioStatus.finished
    assert result.verdict is not None
    assert result.verdict.status is VerdictStatus.uncertain
    assert result.verdict.reason_code == NO_CASES
    assert rig.opener.requests == []


async def test_only_the_first_max_cases_run() -> None:
    result = await Rig().run(1.0, four_rows(), max_cases=2)
    assert result.verdict is not None
    assert result.verdict.status is VerdictStatus.pass_
    assert result.verdict.measure is not None
    assert result.verdict.measure.total == 2


async def test_a_case_that_cannot_fill_the_scenario_counts_as_failing() -> None:
    rig = Rig()
    result = await rig.run(0.5, [{"id": "1"}, {"id": "${TOKEN}"}])
    measure = result.verdict.measure if result.verdict is not None else None
    assert measure is not None
    assert (measure.total, measure.passed) == (2, 1)
    assert "may not contain" in measure.failing[0].reason
    assert len(rig.opener.adapter.driven) == 1


async def test_a_skipped_case_stops_the_table_with_that_verdict() -> None:
    skip = skipped_verdict(SkipReason.precondition_failed, "oracle is not approved")
    rig = Rig(hooks=RecordingHooks(halt_at={0: skip}))
    result = await rig.run(0.5, four_rows())
    assert result.status is RunScenarioStatus.skipped
    assert result.verdict == skip
    assert len(rig.opener.requests) == 1


async def test_cases_that_keep_erroring_end_the_run_as_errored() -> None:
    rig = Rig(opener=FakeOpener(failure=RuntimeError("target is down")))
    result = await rig.run(0.5, [{"id": str(number)} for number in range(1, 9)])
    assert result.status is RunScenarioStatus.errored
    assert result.verdict is not None
    assert result.verdict.reason_code == ATTEMPT_ERRORED
    assert len(rig.opener.requests) == 5


async def test_the_table_is_loaded_from_the_source_and_driven() -> None:
    rig = Rig()
    doc = scenario_doc(0.5)
    source = FixedSource(rows_from_csv("id\n1\n2\n3\n", "seeds/cases.csv", 10))
    result = await drive_case_table(make_spec(doc), rig.parts(), rig.progress, source)
    assert result.verdict is not None
    assert result.verdict.measure is not None
    assert (result.verdict.measure.total, result.verdict.measure.passed) == (3, 2)


async def test_a_table_that_cannot_be_loaded_is_uncertain() -> None:
    rig = Rig()
    doc = scenario_doc(0.5)
    unreadable = FixedSource(rows_from_csv("id,id\n1,2\n", "seeds/cases.csv", 10))
    for source in (unreadable, None):
        result = await drive_case_table(make_spec(doc), rig.parts(), rig.progress, source)
        assert result.verdict is not None
        assert result.verdict.status is VerdictStatus.uncertain
        assert result.verdict.reason_code == CASES_UNAVAILABLE
    assert rig.opener.requests == []


def test_oracle_rows_are_gated_like_gold_and_turned_into_text() -> None:
    rows: list[dict[str, JsonValue]] = [{"id": 1, "label": "a"}, {"id": 2, "label": None}]
    good = OracleStanding("labelled", OracleApproval.approved, OracleResultStatus.ok)
    loaded = oracle_case_rows("labelled", good, rows, False, 10)
    assert loaded.blocked is None
    assert list(loaded.rows) == [{"id": "1", "label": "a"}, {"id": "2", "label": ""}]
    unapproved = OracleStanding("labelled", OracleApproval.unreviewed, OracleResultStatus.ok)
    assert oracle_case_rows("labelled", unapproved, rows, False, 10).blocked is not None
    cut = oracle_case_rows("labelled", good, rows, True, 10)
    assert cut.blocked is not None


def test_a_rate_is_shown_without_a_trailing_zero() -> None:
    assert [percent(0.84), percent(1), percent(0.995), percent(0)] == ["84", "100", "99.5", "0"]
