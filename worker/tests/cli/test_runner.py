from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import RunScenarioStatus, SkipReason, VerdictStatus
from tessa_api.schemas.scenario import ScenarioDoc, ScenarioStep
from tessa_api.schemas.temporal import AttemptResult
from tessa_worker.activities.drive_ports import AdapterOpenError, NoStepHooks
from tessa_worker.adapters.base import StepRecord
from tessa_worker.cli.bundle_loader import LocalBundle, LocalScenario
from tessa_worker.cli.runner import (
    EXIT_FAIL,
    EXIT_PASS,
    EXIT_UNCERTAIN,
    RunnerError,
    ScenarioRunner,
    aggregate_attempts,
    exit_code_of,
    model_grading_reason,
    outcome_line,
    public_base_url,
    select_scenarios,
    summary_lines,
)
from tessa_worker.engine.local_report import LocalRun, ScenarioOutcome
from tessa_worker.verdicts import (
    ATTEMPT_ERRORED,
    ATTEMPTS_DISAGREE,
    ATTEMPTS_UNCERTAIN,
    NO_ATTEMPTS,
    TIER0_FAILED,
    aggregate_attempt_verdicts,
    fail_verdict,
    pass_verdict,
    skipped_verdict,
    uncertain_verdict,
)
from tests.runs.drive_support import SECRET, FakeAdapter, FakeOpener, StepScript, http_record

GRADING_UNAVAILABLE = "grading_unavailable"
STEPS_DIR = "steps/notes-list__anonymous__notes_http"


def manifest_with(check: str) -> BundleManifest:
    document: dict[str, Any] = {
        "schema": "http://localhost:8000/schemas/bundle.v1.json",
        "target_token": "tgt_minimal234567abcdefghi",
        "app": {
            "name": "Notes API",
            "summary": "A small notes service with a JSON API.",
            "kind": "api",
            "how_to_run": "uv run uvicorn notes.main:app --port 8080",
        },
        "interfaces": [{"id": "notes_http", "kind": "http", "base_path": "/api"}],
        "roles": [{"id": "anonymous", "level": 0, "description": "Anyone, no login"}],
        "features": [
            {
                "id": "notes.read.list",
                "area": "Notes",
                "kind": "read",
                "description": "List all notes",
                "interfaces": ["notes_http"],
                "roles": ["all"],
                "invariants": ["tone"],
                "examples": [
                    {
                        "request": {"method": "GET", "path": "/api/notes"},
                        "expected": "A JSON array of notes",
                    }
                ],
            }
        ],
        "invariants": [{"id": "tone", "rule": "The answer is polite", "check": check}],
        "environment": [
            {
                "name": "NOTES_BASE_URL",
                "kind": "url",
                "secret": False,
                "required": True,
                "purpose": "Base URL of the notes service",
                "interfaces": ["notes_http"],
            }
        ],
    }
    return BundleManifest.model_validate(document)


def scenario_doc(
    free_text: str | None = None,
    feature_id: str | None = "notes.read.list",
    scenario_id: str | None = "notes-list",
    title: str = "List the notes",
) -> ScenarioDoc:
    expect: dict[str, Any] = {"status": 200}
    if free_text is not None:
        expect["free_text"] = free_text
    return ScenarioDoc.model_validate(
        {
            "schema_version": 1,
            "id": scenario_id,
            "title": title,
            "feature_id": feature_id,
            "family": "notes",
            "role": "anonymous",
            "interface_id": "notes_http",
            "steps": [
                {
                    "adapter": "http",
                    "request": {"method": "GET", "path": "/api/notes"},
                    "expect": expect,
                }
            ],
        }
    )


def local_scenario(doc: ScenarioDoc, role: str | None = None) -> LocalScenario:
    return LocalScenario(
        key=doc.id or doc.title,
        title=doc.title,
        feature_id=doc.feature_id,
        family=doc.family,
        role=role or doc.role,
        interface_id=doc.interface_id,
        file="scenarios/notes.read.list/list.yaml",
        doc=doc,
    )


def statuses_script(*statuses: int) -> StepScript:
    async def script(step: ScenarioStep, index: int) -> StepRecord:
        return http_record(status=statuses[index % len(statuses)])

    return script


def runner_for(
    tmp_path: Path, opener: FakeOpener, k: int = 1, check: str = "probe"
) -> ScenarioRunner:
    return ScenarioRunner(
        manifest=manifest_with(check),
        opener=opener,
        hooks=NoStepHooks(),
        out_dir=tmp_path,
        k=k,
        timeout_override=None,
        default_timeout=30,
        redact=lambda text: text.replace(SECRET, "${API_TOKEN}"),
    )


def attempt_result(verdict: Verdict | None) -> AttemptResult:
    return AttemptResult(
        status=RunScenarioStatus.finished,
        steps_recorded=1,
        cost_usd=0.0,
        browser_session_id=None,
        verdict=verdict,
        error=None,
    )


def outcome_of(verdict: Verdict) -> ScenarioOutcome:
    return ScenarioOutcome(
        scenario_key="notes-list",
        title="List the notes",
        feature_id="notes.read.list",
        family="notes",
        role="anonymous",
        interface_id="notes_http",
        file="scenarios/notes.read.list/list.yaml",
        attempts=(attempt_result(verdict),),
        verdict=verdict,
        steps_dir=None,
    )


def run_of(*verdicts: Verdict) -> LocalRun:
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    return LocalRun(
        bundle_dir="tessa",
        base_url="http://localhost:8080",
        k=1,
        started_at=moment,
        finished_at=moment,
        scenarios=tuple(outcome_of(verdict) for verdict in verdicts),
        notes=("the seed was not reset because --no-seed was given",),
    )


FLAKY = aggregate_attempt_verdicts([pass_verdict(), fail_verdict("a step failed")])
VERDICTS: dict[str, Callable[[], Verdict]] = {
    "pass": pass_verdict,
    "fail": lambda: fail_verdict("a step failed"),
    "uncertain": lambda: uncertain_verdict("some_code", "not sure"),
    "skipped": lambda: skipped_verdict(SkipReason.adapter_unsupported, "not supported"),
    "flaky": lambda: FLAKY,
}


async def test_a_passing_scenario_runs_every_attempt_and_leaves_step_files(
    tmp_path: Path,
) -> None:
    opener = FakeOpener(FakeAdapter(script=statuses_script(200)))
    outcome = await runner_for(tmp_path, opener, k=2, check="code").run(
        local_scenario(scenario_doc())
    )
    assert outcome.verdict.status is VerdictStatus.pass_
    assert len(outcome.attempts) == 2
    assert [request.attempt for request in opener.requests] == [1, 2]
    assert outcome.steps_dir == STEPS_DIR
    assert (tmp_path / STEPS_DIR / "attempt-1" / "step-000.json").is_file()
    assert (tmp_path / STEPS_DIR / "attempt-2" / "step-000.json").is_file()


async def test_a_pass_that_needs_a_model_becomes_uncertain(tmp_path: Path) -> None:
    opener = FakeOpener(FakeAdapter(script=statuses_script(200)))
    doc = scenario_doc(free_text="A page of notes")
    outcome = await runner_for(tmp_path, opener).run(local_scenario(doc))
    assert outcome.verdict.status is VerdictStatus.uncertain
    assert outcome.verdict.reason_code == GRADING_UNAVAILABLE
    assert outcome.verdict.reason is not None
    assert "free_text" in outcome.verdict.reason


async def test_a_failure_stays_a_failure_when_a_model_would_have_been_asked(
    tmp_path: Path,
) -> None:
    opener = FakeOpener(FakeAdapter(script=statuses_script(500)))
    doc = scenario_doc(free_text="A page of notes")
    outcome = await runner_for(tmp_path, opener).run(local_scenario(doc))
    assert outcome.verdict.status is VerdictStatus.fail
    assert outcome.verdict.reason_code == TIER0_FAILED


async def test_attempts_that_disagree_make_the_scenario_flaky(tmp_path: Path) -> None:
    opener = FakeOpener(FakeAdapter(script=statuses_script(200, 500)))
    outcome = await runner_for(tmp_path, opener, k=2, check="code").run(
        local_scenario(scenario_doc())
    )
    assert outcome.verdict.status is VerdictStatus.flaky
    assert outcome.verdict.reason_code == ATTEMPTS_DISAGREE


async def test_a_skipped_attempt_ends_the_scenario(tmp_path: Path) -> None:
    refusal = AdapterOpenError("the adapter is not supported", SkipReason.adapter_unsupported)
    opener = FakeOpener(failure=refusal)
    outcome = await runner_for(tmp_path, opener, k=3).run(local_scenario(scenario_doc()))
    assert outcome.verdict.status is VerdictStatus.skipped
    assert len(outcome.attempts) == 1
    assert outcome.steps_dir is None


async def test_an_errored_attempt_is_uncertain_and_its_text_is_redacted(tmp_path: Path) -> None:
    opener = FakeOpener(failure=RuntimeError(f"connection refused for {SECRET}"))
    outcome = await runner_for(tmp_path, opener).run(local_scenario(scenario_doc()))
    attempt = outcome.attempts[0]
    assert outcome.verdict.status is VerdictStatus.uncertain
    assert outcome.verdict.reason_code == ATTEMPT_ERRORED
    assert attempt.error is not None
    assert SECRET not in attempt.error
    assert outcome.verdict.reason is not None
    assert SECRET not in outcome.verdict.reason


@pytest.mark.parametrize(
    ("verdicts", "status", "reason_code"),
    [
        ([pass_verdict(), pass_verdict()], VerdictStatus.pass_, None),
        (
            [pass_verdict(), uncertain_verdict("x", "no")],
            VerdictStatus.uncertain,
            ATTEMPTS_UNCERTAIN,
        ),
        ([fail_verdict("a"), uncertain_verdict("x", "no")], VerdictStatus.fail, TIER0_FAILED),
        ([], VerdictStatus.uncertain, NO_ATTEMPTS),
    ],
)
def test_attempts_compose_the_way_the_platform_composes_them(
    verdicts: list[Verdict], status: VerdictStatus, reason_code: str | None
) -> None:
    verdict = aggregate_attempts([attempt_result(item) for item in verdicts])
    assert verdict.status is status
    if reason_code is not None:
        assert verdict.reason_code == reason_code


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["pass", "pass"], EXIT_PASS),
        (["pass", "fail", "uncertain"], EXIT_FAIL),
        (["pass", "uncertain"], EXIT_UNCERTAIN),
        (["pass", "flaky"], EXIT_UNCERTAIN),
        (["pass", "skipped"], EXIT_UNCERTAIN),
        ([], EXIT_UNCERTAIN),
    ],
)
def test_the_exit_code_never_counts_a_non_pass_as_a_pass(names: list[str], expected: int) -> None:
    assert exit_code_of(run_of(*(VERDICTS[name]() for name in names))) == expected


def test_a_free_text_expectation_asks_for_a_model() -> None:
    reason = model_grading_reason(manifest_with("code"), scenario_doc(free_text="A page of notes"))
    assert reason is not None
    assert "step 1" in reason


def test_a_blank_free_text_expectation_does_not() -> None:
    assert model_grading_reason(manifest_with("code"), scenario_doc(free_text="  ")) is None


def test_a_probe_invariant_of_the_feature_asks_for_a_model() -> None:
    reason = model_grading_reason(manifest_with("probe"), scenario_doc())
    assert reason is not None
    assert "tone" in reason


def test_a_code_invariant_or_no_feature_does_not() -> None:
    assert model_grading_reason(manifest_with("code"), scenario_doc()) is None
    assert model_grading_reason(manifest_with("probe"), scenario_doc(feature_id=None)) is None


def bundle_of(*scenarios: LocalScenario) -> LocalBundle:
    return LocalBundle(
        root=Path("tessa"),
        manifest=manifest_with("code"),
        scenarios=scenarios,
        errors=(),
        warnings=(),
    )


def test_scenarios_are_selected_by_key_and_role() -> None:
    first = local_scenario(scenario_doc(scenario_id="notes-one", title="One"))
    second = local_scenario(scenario_doc(scenario_id="notes-two", title="Two"), role="admin")
    bundle = bundle_of(first, second)
    assert select_scenarios(bundle, None, []) == [first, second]
    assert select_scenarios(bundle, None, ["notes-two"]) == [second]
    assert select_scenarios(bundle, "anonymous", []) == [first]


def test_an_unknown_key_or_an_empty_selection_is_an_error() -> None:
    bundle = bundle_of(local_scenario(scenario_doc()))
    with pytest.raises(RunnerError, match="ghost"):
        select_scenarios(bundle, None, ["ghost"])
    with pytest.raises(RunnerError, match="no scenario matches"):
        select_scenarios(bundle, "admin", [])
    with pytest.raises(RunnerError, match="no scenario files"):
        select_scenarios(bundle_of(), None, [])


def test_two_scenarios_for_one_folder_are_refused() -> None:
    first = local_scenario(scenario_doc(scenario_id=None, title="Same title"))
    second = local_scenario(scenario_doc(scenario_id=None, title="Same title"))
    with pytest.raises(RunnerError, match="same folder"):
        select_scenarios(bundle_of(first, second), None, [])


def test_the_summary_names_the_reason_of_every_scenario_that_is_not_a_pass() -> None:
    assert outcome_line(outcome_of(pass_verdict())) == (
        "pass      List the notes [anonymous/notes_http]"
    )
    failed = outcome_line(outcome_of(fail_verdict("step 1 did not complete")))
    assert failed == "fail      List the notes [anonymous/notes_http]: step 1 did not complete"
    lines = summary_lines(run_of(pass_verdict(), fail_verdict("x")), Path("results"))
    assert lines[0] == "note: the seed was not reset because --no-seed was given"
    assert lines[1] == "2 scenario(s): 1 pass, 1 fail, 0 flaky, 0 uncertain, 0 skipped"
    assert lines[2] == "results: results"


def test_credentials_and_query_of_the_base_url_stay_out_of_the_report() -> None:
    assert public_base_url("http://localhost:8080/app") == "http://localhost:8080/app"
    assert public_base_url("https://user:pw@example.test:8443/app?key=1") == (
        "https://example.test:8443/app"
    )
