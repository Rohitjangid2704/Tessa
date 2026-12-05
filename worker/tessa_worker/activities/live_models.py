from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.enums import GoalKind
from tessa_api.schemas.goals import GOAL_ROLE_MAX_LENGTH, GOAL_STATEMENT_MAX_LENGTH


class PrepareLiveSessionInput(BaseModel):
    target_id: UUID
    role: str = Field(min_length=1, max_length=GOAL_ROLE_MAX_LENGTH)
    goal: str = Field(min_length=1, max_length=GOAL_STATEMENT_MAX_LENGTH)
    goal_kind: GoalKind
    kind: Literal["browser", "chat"]
    max_cost_usd: float = Field(ge=0)
    max_minutes: int = Field(ge=1)
    requested_by: UUID


class PrepareLiveSessionResult(BaseModel):
    run_id: UUID
    run_scenario_id: UUID
    interface_id: str
    sim_session_id: UUID | None = Field(description="set for a chat session")
    step_timeout_seconds: int = Field(ge=1)


class ReadObservationInput(BaseModel):
    snapshot_ref: str = Field(min_length=1)
    candidate_ids: list[UUID]


class ReadObservationResult(BaseModel):
    text: str = Field(description="redacted, capped page text with the notes of the checks")
    console_errors: list[str]
    url: str | None = Field(default=None, description="redacted address of the page")


class ReadTurnInput(BaseModel):
    step_id: UUID


class ReadTurnResult(BaseModel):
    index: int = Field(ge=0)
    tools: list[dict[str, Any]]
    cards: list[dict[str, Any]]


class CheckLiveChatInput(BaseModel):
    sim_session_id: UUID
    criteria: list[dict[str, Any]]


class ExportLiveScenarioInput(BaseModel):
    run_id: UUID
    run_scenario_id: UUID
    session_id: UUID
    role: str
    interface_id: str
    goal: str
    title: str | None
    requested_by: UUID


class ExportLiveScenarioResult(BaseModel):
    scenario_id: UUID | None
    reason: str | None
