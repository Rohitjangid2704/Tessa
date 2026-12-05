import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from tessa_api.schemas.common import Viewport
from tessa_api.schemas.enums import ArtifactKind, Tier0Check
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.steps import Tier0Failure, Tier0Result
from tessa_worker.activities.drive_ports import OpenedAdapter, StepAssessment
from tessa_worker.checks.contracts import Tier0Context
from tessa_worker.engine.contracts import AttemptSpec
from tessa_worker.engine.local_sink import LocalStepSink
from tests.runs.drive_support import FakeAdapter, http_record, produced, write_file

ATTEMPT_PATH = Path("steps") / "demo-one__staff__chat" / "attempt-0"
PASSED = Tier0Result(passed=True, failures=[])


def make_spec() -> AttemptSpec:
    scenario = ScenarioDoc.model_validate(
        {
            "schema_version": 1,
            "id": "demo-one",
            "title": "Demo one",
            "feature_id": "demo.feature",
            "family": "demo-family",
            "role": "staff",
            "interface_id": "chat",
            "steps": [
                {
                    "adapter": "http",
                    "label": "step 1",
                    "request": {"method": "GET", "path": "/items"},
                    "expect": {"status": 200},
                }
            ],
        }
    )
    return AttemptSpec(
        run_id=uuid4(),
        run_scenario_id=uuid4(),
        attempt=0,
        read_only=False,
        target_id=uuid4(),
        bundle_id=uuid4(),
        role="staff",
        interface_id="chat",
        scenario=scenario,
        scenario_title="Demo one",
        timeout_seconds=60,
        browser_session_id=uuid4(),
    )


def opened_with(adapter: FakeAdapter) -> OpenedAdapter:
    return OpenedAdapter(
        adapter=adapter,
        redact=lambda text: text,
        tier0_context=Tier0Context(internal_id_patterns=()),
    )


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "source"
    directory.mkdir()
    return directory


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    return tmp_path / "out"


def read_json(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


async def test_record_step_writes_the_step_file_and_moves_the_screenshot(
    out_dir: Path, source_dir: Path
) -> None:
    sink = LocalStepSink(out_dir, make_spec())
    screenshot = write_file(source_dir, "shot.png", b"png-bytes")
    record = http_record(
        label="GET /items",
        cost_usd=0.5,
        artifacts=[produced(screenshot, ArtifactKind.screenshot, "image/png")],
    )

    recorded = await sink.record_step(0, record, PASSED, {"note": "from the hook"})

    assert recorded.index == 0
    assert recorded.screenshots == 1
    assert not screenshot.exists()
    assert sink.cost_usd == 0.5
    assert not sink.session_started
    attempt_dir = out_dir / ATTEMPT_PATH
    document = read_json(attempt_dir / "step-000.json")
    assert document["index"] == 0
    assert document["label"] == "GET /items"
    assert document["adapter"] == "http"
    assert document["ok"] is True
    assert document["tier0"] == {"passed": True, "failures": []}
    assert document["extra"] == {"note": "from the hook"}
    [artifact] = document["artifacts"]
    assert artifact["kind"] == "screenshot"
    assert artifact["mime"] == "image/png"
    assert artifact["path"] == "artifacts/step-000-00-screenshot.png"
    assert artifact["size_bytes"] == len(b"png-bytes")
    assert (attempt_dir / artifact["path"]).read_bytes() == b"png-bytes"


async def test_apply_assessment_merges_failures_and_columns(out_dir: Path) -> None:
    sink = LocalStepSink(out_dir, make_spec())
    recorded = await sink.record_step(2, http_record(), PASSED, {"first": 1})
    failure = Tier0Failure(check=Tier0Check.fields, message="row missing", expected=1, actual=0)

    merged = await sink.apply_assessment(
        recorded, PASSED, StepAssessment(failures=(failure,), step_columns={"second": 2})
    )

    assert merged.passed is False
    assert merged.failures == [failure]
    document = read_json(out_dir / ATTEMPT_PATH / "step-002.json")
    assert document["tier0"]["passed"] is False
    assert [item["message"] for item in document["tier0"]["failures"]] == ["row missing"]
    assert document["extra"] == {"first": 1, "second": 2}


async def test_apply_assessment_without_findings_returns_the_same_result(
    out_dir: Path,
) -> None:
    sink = LocalStepSink(out_dir, make_spec())
    recorded = await sink.record_step(0, http_record(), PASSED, {})

    merged = await sink.apply_assessment(recorded, PASSED, StepAssessment())

    assert merged is PASSED
    assert read_json(out_dir / ATTEMPT_PATH / "step-000.json")["tier0"]["passed"] is True


async def test_session_files_hold_the_viewport_recording_and_trace(
    out_dir: Path, source_dir: Path
) -> None:
    sink = LocalStepSink(out_dir, make_spec())
    adapter = FakeAdapter(viewport=Viewport(width=800, height=600))

    await sink.start_session(opened_with(adapter), "Demo one")

    assert sink.session_started
    session_path = out_dir / ATTEMPT_PATH / "session.json"
    started = read_json(session_path)
    assert started["status"] == "active"
    assert started["viewport"] == {"width": 800, "height": 600}
    assert started["scenario_title"] == "Demo one"

    recording = write_file(source_dir, "video.webm", b"video")
    trace = write_file(source_dir, "trace.zip", b"trace")
    await sink.end_session(
        [
            produced(recording, ArtifactKind.recording, "video/webm"),
            produced(trace, ArtifactKind.trace, "application/zip"),
        ]
    )

    ended = read_json(session_path)
    assert ended["status"] == "ended"
    assert ended["ended_at"] is not None
    assert ended["recording"]["path"] == "artifacts/session-01-recording.webm"
    assert ended["trace"]["path"] == "artifacts/session-02-trace.zip"
    assert not recording.exists()
    assert not trace.exists()
    attempt_dir = out_dir / ATTEMPT_PATH
    assert (attempt_dir / ended["recording"]["path"]).read_bytes() == b"video"
    assert (attempt_dir / ended["trace"]["path"]).read_bytes() == b"trace"


async def test_a_step_trace_stands_in_when_the_session_has_none(
    out_dir: Path, source_dir: Path
) -> None:
    sink = LocalStepSink(out_dir, make_spec())
    await sink.start_session(opened_with(FakeAdapter()), "Demo one")
    trace = write_file(source_dir, "step-trace.zip", b"trace")
    await sink.record_step(
        0,
        http_record(artifacts=[produced(trace, ArtifactKind.trace, "application/zip")]),
        PASSED,
        {},
    )

    await sink.end_session([])

    ended = read_json(out_dir / ATTEMPT_PATH / "session.json")
    assert ended["recording"] is None
    assert ended["trace"]["path"] == "artifacts/step-000-00-trace.zip"
