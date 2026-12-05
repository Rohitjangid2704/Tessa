"""The contract between the shared step loop and the places that run it.

The step loop (`tessa_worker.engine.loop.drive_attempt`) runs one attempt of one scenario: it opens
the adapter, drives the steps, grades them with the code checks, composes the attempt verdict and
closes everything. It knows nothing about Postgres, Temporal or files. Everything that differs
between the platform and the command line sits behind `StepSink`:

- `tessa_worker.engine.db_sink.DbStepSink` writes rows and events (the platform).
- `tessa_worker.engine.local_sink.LocalStepSink` writes JSON files (the command line).

The worker activity and `tessa run` must call the same `drive_attempt`, so that a scenario gets the
same verdict in both.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.steps import Tier0Result
from tessa_worker.activities.drive_ports import (
    AdapterOpener,
    OpenedAdapter,
    StepAssessment,
    StepHooks,
)
from tessa_worker.adapters.base import ProducedArtifact, StepRecord
from tessa_worker.checks.contracts import Tier0Evaluator


@dataclass(frozen=True, slots=True)
class AttemptSpec:
    """Everything the loop needs to know about one attempt, already loaded."""

    run_id: UUID
    run_scenario_id: UUID
    attempt: int
    read_only: bool
    target_id: UUID
    bundle_id: UUID
    role: str
    interface_id: str
    scenario: ScenarioDoc
    scenario_title: str
    timeout_seconds: int
    browser_session_id: UUID


@dataclass(frozen=True, slots=True)
class RecordedStep:
    """What a sink hands back after it stored a step."""

    step_id: UUID
    index: int
    screenshots: int


@dataclass(slots=True)
class AttemptProgress:
    """Counters that the platform activity reads for its Temporal heartbeat."""

    step_index: int = -1
    steps_recorded: int = 0

    def details(self) -> dict[str, int]:
        return {"step_index": self.step_index, "steps_recorded": self.steps_recorded}


class StepSink(Protocol):
    """Where the loop puts what it finds. One sink serves one attempt."""

    @property
    def session_started(self) -> bool:
        """True after `start_session` ran; the loop then calls `end_session` on release."""
        ...

    @property
    def cost_usd(self) -> float:
        """Money spent by the steps recorded so far."""
        ...

    async def start_session(self, opened: OpenedAdapter, scenario_title: str) -> None:
        """A live (browser) session began. Called once, before the first step."""
        ...

    async def record_step(
        self,
        index: int,
        record: StepRecord,
        tier0: Tier0Result,
        prepared_columns: Mapping[str, JsonValue],
    ) -> RecordedStep:
        """Store the step, its artifacts and the first code check result."""
        ...

    async def apply_assessment(
        self, recorded: RecordedStep, tier0: Tier0Result, assessment: StepAssessment
    ) -> Tier0Result:
        """Merge what the step hooks found into the stored step. Return the merged result."""
        ...

    async def announce_step(
        self, recorded: RecordedStep, record: StepRecord, failure_count: int
    ) -> None:
        """Tell whoever watches that the step is done (events on the platform)."""
        ...

    async def end_session(self, produced: Sequence[ProducedArtifact]) -> None:
        """The live session ended; `produced` holds the recording and the trace."""
        ...


@dataclass(frozen=True, slots=True)
class EngineParts:
    """The collaborators of the loop."""

    adapters: AdapterOpener
    tier0: Tier0Evaluator
    hooks: StepHooks
    sink: StepSink
    extra: Mapping[str, JsonValue] = field(default_factory=dict)
