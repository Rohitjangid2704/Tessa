import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import RunScenarioStatus, SkipReason
from tessa_api.schemas.temporal import AttemptResult
from tessa_worker.engine.local_report import LocalRun, ScenarioOutcome
from tessa_worker.engine.report_files import scenario_steps_dir, write_junit, write_run_json
from tessa_worker.verdicts import fail_verdict, pass_verdict, skipped_verdict, uncertain_verdict

STARTED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
FINISHED = datetime(2026, 1, 2, 3, 5, 5, tzinfo=UTC)


def outcome(
    key: str, verdict: Verdict, steps_dir: str | None = None, error: str | None = None
) -> ScenarioOutcome:
    attempt = AttemptResult(
        status=RunScenarioStatus.finished,
        steps_recorded=2,
        cost_usd=0.25,
        browser_session_id=None,
        verdict=verdict,
        error=error,
    )
    return ScenarioOutcome(
        scenario_key=key,
        title=f"Title {key}",
        feature_id="demo.feature",
        family="demo-family",
        role="staff",
        interface_id="chat",
        file=f"scenarios/{key}.yaml",
        attempts=(attempt,),
        verdict=verdict,
        steps_dir=steps_dir,
    )


def make_run(tmp_path: Path, scenarios: tuple[ScenarioOutcome, ...]) -> LocalRun:
    return LocalRun(
        bundle_dir=str(tmp_path / "bundle"),
        base_url="http://target.test",
        k=1,
        started_at=STARTED,
        finished_at=FINISHED,
        scenarios=scenarios,
        notes=("seed skipped",),
    )


def four_outcomes() -> tuple[ScenarioOutcome, ...]:
    return (
        outcome("one", pass_verdict(), steps_dir="steps/one__staff__chat"),
        outcome("two", fail_verdict("boom")),
        outcome("three", uncertain_verdict("attempt_errored", "no answer"), error="no answer"),
        outcome("four", skipped_verdict(SkipReason.service_down, "down")),
    )


def test_scenario_steps_dir_keeps_only_safe_characters() -> None:
    assert scenario_steps_dir("a b/c", "staff", "chat") == "steps/a_b_c__staff__chat"
    assert scenario_steps_dir("demo-1.x", "r_1", "i") == "steps/demo-1.x__r_1__i"


def test_write_run_json_has_header_summary_and_scenarios(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"

    path = write_run_json(make_run(tmp_path, four_outcomes()), out_dir)

    assert path == out_dir / "report.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["schema_version"] == 1
    assert document["base_url"] == "http://target.test"
    assert document["k"] == 1
    assert document["started_at"] == "2026-01-02T03:04:05.000Z"
    assert document["finished_at"] == "2026-01-02T03:05:05.000Z"
    assert document["notes"] == ["seed skipped"]
    assert document["summary"] == {
        "total": 4,
        "pass": 1,
        "fail": 1,
        "flaky": 0,
        "uncertain": 1,
        "skipped": 1,
    }
    scenarios = document["scenarios"]
    assert [item["scenario_key"] for item in scenarios] == ["one", "two", "three", "four"]
    assert scenarios[0]["steps_dir"] == "steps/one__staff__chat"
    assert scenarios[1]["verdict"]["status"] == "fail"
    assert scenarios[1]["verdict"]["reason"] == "boom"
    assert scenarios[3]["verdict"]["skip_reason"] == "service_down"
    attempt = scenarios[2]["attempts"][0]
    assert attempt["index"] == 0
    assert attempt["status"] == "finished"
    assert attempt["steps_recorded"] == 2
    assert attempt["cost_usd"] == 0.25
    assert attempt["error"] == "no answer"


def test_write_junit_marks_fail_uncertain_and_skipped(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    step_dir = out_dir / "steps" / "one__staff__chat" / "attempt-0"
    step_dir.mkdir(parents=True)
    (step_dir / "step-000.json").write_text('{"latency_ms": 1500}', encoding="utf-8")
    (step_dir / "step-001.json").write_text('{"latency_ms": 500}', encoding="utf-8")

    path = write_junit(make_run(tmp_path, four_outcomes()), out_dir)

    assert path == out_dir / "junit.xml"
    suite = ET.parse(path).getroot()
    assert suite.tag == "testsuite"
    assert suite.get("name") == "bundle"
    assert suite.get("tests") == "4"
    assert suite.get("failures") == "2"
    assert suite.get("skipped") == "1"
    assert suite.get("time") == "2.000"
    cases = suite.findall("testcase")
    assert len(cases) == 4
    assert cases[0].get("classname") == "demo.feature.demo-family"
    assert cases[0].get("name") == "Title one [staff/chat]"
    assert cases[0].get("time") == "2.000"
    assert len(list(cases[0])) == 0
    failed = cases[1].find("failure")
    assert failed is not None
    assert failed.get("message") == "boom"
    uncertain = cases[2].find("failure")
    assert uncertain is not None
    assert uncertain.get("type") == "uncertain"
    assert uncertain.get("message") == "no answer"
    skipped = cases[3].find("skipped")
    assert skipped is not None
    assert skipped.get("message") == "down"
    assert cases[3].get("time") == "0.000"
    notes = suite.find("system-out")
    assert notes is not None
    assert notes.text == "seed skipped"


def test_write_junit_creates_the_output_folder(tmp_path: Path) -> None:
    out_dir = tmp_path / "missing" / "deeper"

    path = write_junit(make_run(tmp_path, ()), out_dir)

    assert path.is_file()
    assert ET.parse(path).getroot().get("tests") == "0"
