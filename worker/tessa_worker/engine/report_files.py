"""The files that `tessa run` leaves in its output folder: report.json and junit.xml.

report.json (schema_version 1) is the stable, machine readable result of a local run:

    {
      "schema_version": 1,
      "bundle_dir": ..., "base_url": ..., "k": ...,
      "started_at": ..., "finished_at": ...,        # ISO 8601 UTC with a trailing Z
      "notes": [...],                               # warnings that are not scenario results
      "summary": {"total", "pass", "fail", "flaky", "uncertain", "skipped"},
      "scenarios": [
        {"scenario_key", "title", "feature_id", "family", "role", "interface_id", "file",
         "verdict": {"status", "tier", "confidence", "reason_code", "reason", "skip_reason"},
         "attempts": [{"index", "status", "steps_recorded", "cost_usd", "error", "verdict"}],
         "steps_dir": "steps/<key>__<role>__<interface>" or null}
      ]
    }

The verdict statuses are the values of the API's `VerdictStatus`. `steps_dir` is relative to the
output folder. An uncertain scenario is never counted as a pass.
"""

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

from tessa_api.schemas.common import format_timestamp
from tessa_api.schemas.enums import VerdictStatus
from tessa_worker.engine.local_report import LocalRun, ScenarioOutcome

REPORT_SCHEMA_VERSION = 1
REPORT_JSON_NAME = "report.json"
JUNIT_XML_NAME = "junit.xml"
STEPS_ROOT = "steps"

_UNSAFE_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]")
_XML_FORBIDDEN_CHARACTERS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_MESSAGE_LIMIT = 500


def safe_name(value: str) -> str:
    return _UNSAFE_NAME_CHARACTERS.sub("_", value)


def scenario_steps_dir(scenario_key: str, role: str, interface_id: str) -> str:
    parts = (safe_name(scenario_key), safe_name(role), safe_name(interface_id))
    return f"{STEPS_ROOT}/{'__'.join(parts)}"


def attempt_dir_name(attempt: int) -> str:
    return f"attempt-{attempt}"


def step_file_name(index: int) -> str:
    return f"step-{index:03d}.json"


def write_json_file(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False)
    path.write_text(f"{text}\n", encoding="utf-8")


def write_run_json(run: LocalRun, out_dir: Path) -> Path:
    path = out_dir / REPORT_JSON_NAME
    write_json_file(path, run_document(run))
    return path


def run_document(run: LocalRun) -> dict[str, Any]:
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "bundle_dir": run.bundle_dir,
        "base_url": run.base_url,
        "k": run.k,
        "started_at": format_timestamp(run.started_at),
        "finished_at": format_timestamp(run.finished_at),
        "notes": list(run.notes),
        "summary": summary_document(run),
        "scenarios": [scenario_document(outcome) for outcome in run.scenarios],
    }


def summary_document(run: LocalRun) -> dict[str, int]:
    counts = Counter(outcome.verdict.status for outcome in run.scenarios)
    summary = {"total": len(run.scenarios)}
    for status in VerdictStatus:
        summary[status.value] = counts[status]
    return summary


def scenario_document(outcome: ScenarioOutcome) -> dict[str, Any]:
    return {
        "scenario_key": outcome.scenario_key,
        "title": outcome.title,
        "feature_id": outcome.feature_id,
        "family": outcome.family,
        "role": outcome.role,
        "interface_id": outcome.interface_id,
        "file": outcome.file,
        "verdict": outcome.verdict.model_dump(mode="json"),
        "attempts": [
            {
                "index": index,
                "status": attempt.status.value,
                "steps_recorded": attempt.steps_recorded,
                "cost_usd": attempt.cost_usd,
                "error": attempt.error,
                "verdict": None
                if attempt.verdict is None
                else attempt.verdict.model_dump(mode="json"),
            }
            for index, attempt in enumerate(outcome.attempts)
        ],
        "steps_dir": outcome.steps_dir,
    }


def write_junit(run: LocalRun, out_dir: Path) -> Path:
    suite = ET.Element("testsuite", {"name": suite_name(run)})
    failures = 0
    skipped = 0
    total_seconds = 0.0
    for outcome in run.scenarios:
        seconds = recorded_seconds(outcome, out_dir)
        total_seconds += seconds
        case = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": f"{outcome.feature_id}.{outcome.family}",
                "name": f"{outcome.title} [{outcome.role}/{outcome.interface_id}]",
                "time": f"{seconds:.3f}",
            },
        )
        status = outcome.verdict.status
        text = verdict_text(outcome)
        if status is VerdictStatus.skipped:
            skipped += 1
            ET.SubElement(case, "skipped", {"message": clean_xml(text)})
        elif status is VerdictStatus.fail:
            failures += 1
            failure = ET.SubElement(case, "failure", {"message": clean_xml(text)})
            failure.text = clean_xml(text)
        elif status is not VerdictStatus.pass_:
            failures += 1
            failure = ET.SubElement(
                case, "failure", {"type": status.value, "message": clean_xml(text)}
            )
            failure.text = clean_xml(text)
    suite.set("tests", str(len(run.scenarios)))
    suite.set("failures", str(failures))
    suite.set("errors", "0")
    suite.set("skipped", str(skipped))
    suite.set("time", f"{total_seconds:.3f}")
    suite.set("timestamp", format_timestamp(run.started_at))
    if run.notes:
        ET.SubElement(suite, "system-out").text = clean_xml("\n".join(run.notes))
    ET.indent(suite)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / JUNIT_XML_NAME
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
    return path


def suite_name(run: LocalRun) -> str:
    return Path(run.bundle_dir).name or run.bundle_dir or "tessa"


def verdict_text(outcome: ScenarioOutcome) -> str:
    verdict = outcome.verdict
    text = verdict.reason or verdict.reason_code or verdict.status.value
    return text[:_MESSAGE_LIMIT]


def clean_xml(text: str) -> str:
    return _XML_FORBIDDEN_CHARACTERS.sub("?", text)


def recorded_seconds(outcome: ScenarioOutcome, out_dir: Path) -> float:
    if outcome.steps_dir is None:
        return 0.0
    milliseconds = 0
    for step_file in sorted((out_dir / outcome.steps_dir).glob("attempt-*/step-*.json")):
        try:
            document = json.loads(step_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        latency = document.get("latency_ms") if isinstance(document, dict) else None
        if isinstance(latency, int) and not isinstance(latency, bool):
            milliseconds += latency
    return milliseconds / 1000
