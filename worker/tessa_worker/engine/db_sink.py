from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from tessa_api.db.models import BrowserSessionRow, StepRow
from tessa_api.db.session import SessionFactory
from tessa_api.ids import new_id
from tessa_api.schemas.artifacts import StoredArtifact
from tessa_api.schemas.enums import ArtifactKind, BrowserSessionStatus
from tessa_api.schemas.steps import BrowserStepResponse, Tier0Result
from tessa_api.schemas.streams import (
    BrowserSessionEndedPayload,
    BrowserSessionStartedPayload,
    StepRecordedPayload,
)
from tessa_api.services.artifact_store import ArtifactStore
from tessa_worker.activities.drive_ports import LiveSessionAdapter, OpenedAdapter, StepAssessment
from tessa_worker.adapters.base import ProducedArtifact, StepRecord
from tessa_worker.engine.contracts import AttemptProgress, RecordedStep
from tessa_worker.engine.loop import DEFAULT_VIEWPORT
from tessa_worker.event_client import EventBatcher, build_event

LOOP_OWNED_STEP_COLUMNS = frozenset(
    {
        "id",
        "run_scenario_id",
        "run_id",
        "attempt",
        "index",
        "adapter",
        "label",
        "request",
        "response",
        "response_truncated",
        "ask",
        "answer",
        "tools",
        "cards",
        "tier0",
        "latency_ms",
        "cost_usd",
        "artifacts",
        "ok",
        "tier0_failure_count",
        "screenshot_count",
        "started_at",
        "finished_at",
    }
)
STEP_TABLE_COLUMNS = frozenset(column.name for column in StepRow.__table__.columns)
USD_QUANTUM = Decimal("0.000001")


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_money(value: float) -> Decimal:
    return Decimal(str(value)).quantize(USD_QUANTUM)


def validated_step_columns(columns: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    unknown = set(columns) - STEP_TABLE_COLUMNS
    owned = set(columns) & LOOP_OWNED_STEP_COLUMNS
    if unknown or owned:
        raise ValueError(
            f"step hooks may only set extra step columns; rejected {sorted(unknown | owned)}"
        )
    return dict(columns)


class DbStepSink:
    def __init__(
        self,
        session_factory: SessionFactory,
        artifacts: ArtifactStore,
        batcher: EventBatcher,
        run_id: UUID,
        run_scenario_id: UUID,
        attempt: int,
        browser_session_id: UUID,
        progress: AttemptProgress,
    ) -> None:
        self.session_factory = session_factory
        self.artifacts = artifacts
        self.batcher = batcher
        self.run_id = run_id
        self.run_scenario_id = run_scenario_id
        self.attempt = attempt
        self.browser_session_id = browser_session_id
        self.progress = progress
        self.started = False
        self.spent_usd = 0.0
        self.step_traces: list[StoredArtifact] = []

    @property
    def session_started(self) -> bool:
        return self.started

    @property
    def cost_usd(self) -> float:
        return self.spent_usd

    async def start_session(self, opened: OpenedAdapter, scenario_title: str) -> None:
        adapter = opened.adapter
        viewport = adapter.viewport if isinstance(adapter, LiveSessionAdapter) else DEFAULT_VIEWPORT
        started_at = utc_now()
        async with self.session_factory() as session:
            session.add(
                BrowserSessionRow(
                    id=self.browser_session_id,
                    run_id=self.run_id,
                    run_scenario_id=self.run_scenario_id,
                    attempt=self.attempt,
                    status=BrowserSessionStatus.active,
                    viewport=viewport.model_dump(mode="json"),
                    started_at=started_at,
                )
            )
            await session.commit()
        self.started = True
        self.batcher.add(
            build_event(
                self.run_id,
                "browser_session.started",
                BrowserSessionStartedPayload(
                    browser_session_id=self.browser_session_id,
                    run_scenario_id=self.run_scenario_id,
                    attempt=self.attempt,
                    viewport=viewport,
                    scenario_title=scenario_title,
                    started_at=started_at,
                ),
                f"browser_session.started:{self.browser_session_id}",
            )
        )

    async def record_step(
        self,
        index: int,
        record: StepRecord,
        tier0: Tier0Result,
        prepared_columns: Mapping[str, JsonValue],
    ) -> RecordedStep:
        stored = await self.file_artifacts(record.artifacts)
        self.step_traces.extend(item for item in stored if item.kind is ArtifactKind.trace)
        extra_columns = validated_step_columns(prepared_columns)
        screenshots = sum(item.kind is ArtifactKind.screenshot for item in stored)
        values: dict[str, Any] = {
            "run_scenario_id": self.run_scenario_id,
            "run_id": self.run_id,
            "attempt": self.attempt,
            "index": index,
            "adapter": record.adapter,
            "label": record.label,
            "request": record.request.model_dump(mode="json"),
            "response": None
            if record.response is None
            else record.response.model_dump(mode="json"),
            "response_truncated": record.response_truncated,
            "ask": record.ask,
            "answer": record.answer,
            "tools": [tool.model_dump(mode="json") for tool in record.tools],
            "cards": record.cards,
            "tier0": tier0.model_dump(mode="json"),
            "latency_ms": record.latency_ms,
            "cost_usd": to_money(record.cost_usd),
            "artifacts": [item.model_dump(mode="json") for item in stored],
            "ok": record.ok,
            "tier0_failure_count": len(tier0.failures),
            "screenshot_count": screenshots,
            "started_at": record.started_at,
            "finished_at": record.finished_at,
            **extra_columns,
        }
        async with self.session_factory() as session:
            step_id = await session.scalar(
                insert(StepRow)
                .values(id=new_id(), **values)
                .on_conflict_do_update(
                    index_elements=[StepRow.run_scenario_id, StepRow.attempt, StepRow.index],
                    set_=values,
                )
                .returning(StepRow.id)
            )
            if self.started and isinstance(record.response, BrowserStepResponse):
                await session.execute(
                    update(BrowserSessionRow)
                    .where(BrowserSessionRow.id == self.browser_session_id)
                    .values(last_url=record.response.url)
                )
            await session.commit()
        if step_id is None:
            raise RuntimeError("the step upsert returned no id")
        self.spent_usd += record.cost_usd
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
        values: dict[str, Any] = {
            "tier0": merged.model_dump(mode="json"),
            "tier0_failure_count": len(merged.failures),
            **validated_step_columns(assessment.step_columns),
        }
        async with self.session_factory() as session:
            await session.execute(
                update(StepRow).where(StepRow.id == recorded.step_id).values(**values)
            )
            await session.commit()
        return merged

    async def announce_step(
        self, recorded: RecordedStep, record: StepRecord, failure_count: int
    ) -> None:
        self.batcher.add(
            build_event(
                self.run_id,
                "step.recorded",
                StepRecordedPayload(
                    step_id=recorded.step_id,
                    run_scenario_id=self.run_scenario_id,
                    attempt=self.attempt,
                    index=recorded.index,
                    adapter=record.adapter,
                    label=record.label,
                    ok=record.ok,
                    latency_ms=record.latency_ms,
                    cost_usd=record.cost_usd,
                    tier0_failure_count=failure_count,
                    screenshot_count=recorded.screenshots,
                ),
                f"step.recorded:{self.run_scenario_id}:{self.attempt}:{recorded.index}",
            )
        )

    async def end_session(self, produced: Sequence[ProducedArtifact]) -> None:
        stored = await self.file_artifacts(produced)
        recording = next((item for item in stored if item.kind is ArtifactKind.recording), None)
        trace = next(
            (item for item in stored if item.kind is ArtifactKind.trace),
            self.step_traces[0] if self.step_traces else None,
        )
        ended_at = utc_now()
        async with self.session_factory() as session:
            await session.execute(
                update(BrowserSessionRow)
                .where(BrowserSessionRow.id == self.browser_session_id)
                .values(
                    status=BrowserSessionStatus.ended,
                    ended_at=ended_at,
                    recording=None if recording is None else recording.model_dump(mode="json"),
                    trace=None if trace is None else trace.model_dump(mode="json"),
                )
            )
            await session.commit()
        self.batcher.add(
            build_event(
                self.run_id,
                "browser_session.ended",
                BrowserSessionEndedPayload(
                    browser_session_id=self.browser_session_id,
                    run_scenario_id=self.run_scenario_id,
                    has_recording=recording is not None,
                    has_trace=trace is not None,
                    ended_at=ended_at,
                ),
                f"browser_session.ended:{self.browser_session_id}",
            )
        )

    async def file_artifacts(self, produced: Sequence[ProducedArtifact]) -> list[StoredArtifact]:
        stored: list[StoredArtifact] = []
        for item in produced:
            stored.append(await self.artifacts.put(new_id(), item.path, item.kind, item.mime))
            item.path.unlink(missing_ok=True)
        return stored
