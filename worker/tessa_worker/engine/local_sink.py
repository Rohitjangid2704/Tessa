"""The step sink of the command line: it writes JSON files and moves the artifacts into a folder.

Layout of one attempt, below the output folder:

    steps/<key>__<role>__<interface>/attempt-<n>/step-<index>.json
    steps/<key>__<role>__<interface>/attempt-<n>/session.json     (browser attempts only)
    steps/<key>__<role>__<interface>/attempt-<n>/artifacts/...    (screenshots, trace, recording)

Paths that a JSON file mentions are relative to the attempt folder and use forward slashes.
"""

import asyncio
import shutil
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from pydantic import JsonValue

from tessa_api.schemas.common import Viewport, format_timestamp
from tessa_api.schemas.enums import ArtifactKind
from tessa_api.schemas.steps import BrowserStepResponse, Tier0Result
from tessa_worker.activities.drive_ports import LiveSessionAdapter, OpenedAdapter, StepAssessment
from tessa_worker.adapters.base import ProducedArtifact, StepRecord
from tessa_worker.engine.contracts import AttemptSpec, RecordedStep
from tessa_worker.engine.report_files import (
    attempt_dir_name,
    scenario_steps_dir,
    step_file_name,
    write_json_file,
)

ARTIFACTS_DIR_NAME = "artifacts"
SESSION_FILE_NAME = "session.json"
DEFAULT_VIEWPORT = Viewport(width=1280, height=720)


def move_artifact(source: Path, destination: Path) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, destination)
    return destination.stat().st_size


class LocalStepSink:
    """Implements `StepSink` for one attempt of a local run."""

    def __init__(self, out_dir: Path, spec: AttemptSpec) -> None:
        self.spec = spec
        key = spec.scenario.id or spec.scenario_title
        steps_dir = out_dir / scenario_steps_dir(key, spec.role, spec.interface_id)
        self.attempt_dir = steps_dir / attempt_dir_name(spec.attempt)
        self._cost_usd = 0.0
        self._session_started = False
        self._documents: dict[UUID, dict[str, Any]] = {}
        self._step_traces: list[dict[str, Any]] = []
        self._session: dict[str, Any] = {}
        self._last_url: str | None = None
        self._session_files = 0

    @property
    def session_started(self) -> bool:
        return self._session_started

    @property
    def cost_usd(self) -> float:
        return self._cost_usd

    async def start_session(self, opened: OpenedAdapter, scenario_title: str) -> None:
        adapter = opened.adapter
        viewport = adapter.viewport if isinstance(adapter, LiveSessionAdapter) else DEFAULT_VIEWPORT
        self._session = {
            "browser_session_id": str(self.spec.browser_session_id),
            "scenario_title": scenario_title,
            "status": "active",
            "viewport": viewport.model_dump(mode="json"),
            "started_at": format_timestamp(datetime.now(UTC)),
            "ended_at": None,
            "last_url": None,
            "recording": None,
            "trace": None,
            "artifacts": [],
        }
        await self._write_session()
        self._session_started = True

    async def record_step(
        self,
        index: int,
        record: StepRecord,
        tier0: Tier0Result,
        prepared_columns: Mapping[str, JsonValue],
    ) -> RecordedStep:
        stored: list[dict[str, Any]] = []
        for position, item in enumerate(record.artifacts):
            name = f"step-{index:03d}-{position:02d}-{item.kind.value}{item.path.suffix}"
            stored.append(await self._file_artifact(item, name))
        self._step_traces.extend(entry for entry in stored if entry["kind"] == "trace")
        document: dict[str, Any] = {
            "index": index,
            **record.model_dump(mode="json", exclude={"artifacts"}),
            "tier0": tier0.model_dump(mode="json"),
            "artifacts": stored,
            "extra": dict(prepared_columns),
        }
        step_id = uuid4()
        self._documents[step_id] = document
        await self._write_step(index, document)
        if isinstance(record.response, BrowserStepResponse):
            self._last_url = record.response.url
        self._cost_usd += record.cost_usd
        screenshots = sum(entry["kind"] == ArtifactKind.screenshot.value for entry in stored)
        return RecordedStep(step_id=step_id, index=index, screenshots=screenshots)

    async def apply_assessment(
        self, recorded: RecordedStep, tier0: Tier0Result, assessment: StepAssessment
    ) -> Tier0Result:
        if not assessment.failures and not assessment.step_columns:
            return tier0
        merged = Tier0Result(
            passed=tier0.passed and not assessment.failures,
            failures=[*tier0.failures, *assessment.failures],
        )
        document = self._documents[recorded.step_id]
        document["tier0"] = merged.model_dump(mode="json")
        document["extra"] = {**document["extra"], **assessment.step_columns}
        await self._write_step(recorded.index, document)
        return merged

    async def announce_step(
        self, recorded: RecordedStep, record: StepRecord, failure_count: int
    ) -> None:
        return None

    async def end_session(self, produced: Sequence[ProducedArtifact]) -> None:
        stored: list[dict[str, Any]] = []
        for item in produced:
            self._session_files += 1
            name = f"session-{self._session_files:02d}-{item.kind.value}{item.path.suffix}"
            stored.append(await self._file_artifact(item, name))
        recording = next((entry for entry in stored if entry["kind"] == "recording"), None)
        trace = next(
            (entry for entry in stored if entry["kind"] == "trace"),
            self._step_traces[0] if self._step_traces else None,
        )
        self._session.update(
            {
                "status": "ended",
                "ended_at": format_timestamp(datetime.now(UTC)),
                "last_url": self._last_url,
                "recording": recording,
                "trace": trace,
                "artifacts": stored,
            }
        )
        await self._write_session()

    async def _write_session(self) -> None:
        path = self.attempt_dir / SESSION_FILE_NAME
        await asyncio.to_thread(write_json_file, path, self._session)

    async def _file_artifact(self, item: ProducedArtifact, name: str) -> dict[str, Any]:
        destination = self.attempt_dir / ARTIFACTS_DIR_NAME / name
        size = await asyncio.to_thread(move_artifact, item.path, destination)
        return {
            "kind": item.kind.value,
            "mime": item.mime,
            "path": f"{ARTIFACTS_DIR_NAME}/{name}",
            "size_bytes": size,
        }

    async def _write_step(self, index: int, document: dict[str, Any]) -> None:
        path = self.attempt_dir / step_file_name(index)
        await asyncio.to_thread(write_json_file, path, document)
