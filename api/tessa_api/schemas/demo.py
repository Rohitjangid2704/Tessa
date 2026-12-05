from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class DemoState(StrEnum):
    idle = "idle"
    running = "running"
    finished = "finished"
    failed = "failed"


class DemoStepStatus(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class DemoStep(BaseModel):
    key: str = Field(description="stable id of the step")
    title: str
    status: DemoStepStatus
    detail: str = Field(description="what the step found, once it is done or has failed")


class DemoRead(BaseModel):
    available: bool = Field(
        description="false when this Tessa has no demo app configured (TESSA_DEMO_URL is empty)"
    )
    state: DemoState
    steps: list[DemoStep]
    target_id: UUID | None = Field(description="the demo target, once it exists")
    run_id: UUID | None = Field(description="the run of the demo, once it has started")
    finding_id: UUID | None = Field(description="the finding the run filed, when it is done")
    error: str | None = Field(description="why the demo stopped, when state is failed")
