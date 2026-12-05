from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.enums import GoalKind
from tessa_api.schemas.goals import GOAL_ROLE_MAX_LENGTH, GOAL_STATEMENT_MAX_LENGTH

LIVE_SESSION_WORKFLOW = "live_session"
LIVE_ACT_UPDATE = "act"
LIVE_TURN_UPDATE = "turn"
LIVE_CHECK_UPDATE = "check"
LIVE_FINISH_UPDATE = "finish"
LIVE_STATE_QUERY = "state"

LIVE_ERROR_SESSION_CAPPED = "session_capped"
LIVE_ERROR_PRODUCTION_REFUSED = "production_refused"


class LiveSessionInput(BaseModel):
    session_id: UUID
    target_id: UUID
    role: str = Field(min_length=1, max_length=GOAL_ROLE_MAX_LENGTH)
    goal: str = Field(min_length=1, max_length=GOAL_STATEMENT_MAX_LENGTH)
    kind: Literal["browser", "chat"]
    max_actions: int = Field(ge=1)
    max_minutes: int = Field(ge=1)
    max_cost_usd: float = Field(ge=0)
    requested_by: UUID
    goal_kind: GoalKind = Field(
        default=GoalKind.reach_state,
        description="attempt_forbidden also switches on the check for pages that open although "
        "the role should not reach them",
    )


class LiveActInput(BaseModel):
    action: dict[str, Any] = Field(
        description="JSON of one explore action: navigate, click, type or read"
    )


class LiveActOutput(BaseModel):
    index: int = Field(ge=0, description="number of the action in the session, from 0")
    ok: bool
    observation: str = Field(description="redacted accessibility snapshot of the page, capped")
    url: str | None
    error: str | None
    actions_left: int = Field(ge=0)
    console_errors: list[str]


class LiveTurnInput(BaseModel):
    message: str


class LiveTurnOutput(BaseModel):
    index: int = Field(ge=0)
    answer: str
    tools: list[dict[str, Any]]
    cards: list[dict[str, Any]]
    error: str | None


class LiveCheckInput(BaseModel):
    criteria: list[dict[str, Any]] = Field(
        description='each item is {"kind": "db"|"tool"|"text"|"judge", "value": "<criterion>"} or '
        '{"source": "<criterion with its typed prefix>"}'
    )


class LiveCheckOutput(BaseModel):
    results: list[dict[str, Any]]
    passed: bool | None = Field(
        description="true when every criterion holds, false when one fails, null when none "
        "failed but some could not be decided"
    )


class LiveFinishInput(BaseModel):
    claim: str | None = None
    assertion: dict[str, Any] | None = Field(
        default=None,
        description='typed check run on the page and on every replay: {"check": "text_contains"'
        '|"text_not_contains"|"console"|"dom_state", "value": "<text>"}',
    )
    save_as_scenario: bool = False
    scenario_title: str | None = None


class LiveFinishOutput(BaseModel):
    status: Literal["finished", "capped", "expired"]
    claim_status: Literal["confirmed", "not_confirmed", "none"]
    finding_id: UUID | None
    scenario_id: UUID | None
    reason: str | None


class LiveSessionState(BaseModel):
    status: Literal["open", "finished", "failed", "expired", "capped"]
    actions_used: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    deadline_at: datetime
    last_url: str | None
    run_id: UUID | None = Field(
        default=None, description="run that holds the steps and findings of the session"
    )
    observation: str | None = Field(
        default=None, description="latest observation, the page as the session opened it at first"
    )
