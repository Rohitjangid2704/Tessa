from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

from tessa_api.schemas.common import Timestamp
from tessa_api.schemas.explore_actions import (
    CLAIM_MAX_CHARS,
    ExploreAction,
    FinishAction,
    SnapshotAssertion,
)
from tessa_api.schemas.goals import CRITERIA_MAX_COUNT, GOAL_ROLE_MAX_LENGTH

LIVE_GOAL_MAX_CHARS = 1000
LIVE_MESSAGE_MAX_CHARS = 2000
LIVE_SCENARIO_TITLE_MAX_CHARS = 200
LIVE_MAX_ACTIONS_LIMIT = 100
LIVE_MAX_MINUTES_LIMIT = 30
LIVE_MAX_COST_USD_LIMIT = 5.0

LiveSessionRole = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=GOAL_ROLE_MAX_LENGTH)
]
LiveSessionGoal = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LIVE_GOAL_MAX_CHARS)
]


class LiveSessionKind(StrEnum):
    browser = "browser"
    chat = "chat"


class LiveSessionStatus(StrEnum):
    open = "open"
    finished = "finished"
    failed = "failed"
    expired = "expired"
    capped = "capped"


class LiveStepKind(StrEnum):
    action = "action"
    turn = "turn"


class LiveClaimStatus(StrEnum):
    confirmed = "confirmed"
    not_confirmed = "not_confirmed"
    none = "none"


class LiveSessionCreate(BaseModel):
    target_id: UUID
    role: LiveSessionRole = Field(description="role of the manifest the session signs in as")
    goal: LiveSessionGoal = Field(description="what the session sets out to do or find")
    kind: LiveSessionKind = LiveSessionKind.browser
    max_actions: int = Field(default=40, ge=1, le=LIVE_MAX_ACTIONS_LIMIT)
    max_minutes: int = Field(default=15, ge=1, le=LIVE_MAX_MINUTES_LIMIT)
    max_cost_usd: float = Field(default=0.5, ge=0, le=LIVE_MAX_COST_USD_LIMIT)


class LiveSessionStep(BaseModel):
    index: int = Field(ge=0, description="position of the step in the session")
    kind: LiveStepKind
    summary: str = Field(description="what the step did; never holds page text or typed text")
    ok: bool
    url: str | None = Field(description="address of the page after the step, redacted")
    at: Timestamp


class LiveSession(BaseModel):
    id: UUID
    target_id: UUID
    kind: LiveSessionKind
    role: str
    goal: str
    status: LiveSessionStatus
    actions_used: int = Field(ge=0)
    max_actions: int
    max_minutes: int
    max_cost_usd: float
    cost_usd: float
    deadline_at: Timestamp = Field(description="when the session ends by itself")
    last_url: str | None
    created_by: UUID | None = Field(description="null when the user was removed")
    created_at: Timestamp
    finished_at: Timestamp | None
    claim: str | None = Field(description="what the session claimed when it finished")
    claim_status: LiveClaimStatus = Field(
        description="confirmed when replay reproduced the claim, not_confirmed when it did not, "
        "none when the session made no claim"
    )
    finding_id: UUID | None
    scenario_id: UUID | None
    steps: list[LiveSessionStep] = Field(
        description="steps in order; empty in lists, filled on the single read and after a call"
    )


class LiveSessionPage(BaseModel):
    items: list[LiveSession]
    next_cursor: str | None
    total: int | None


class LiveActionRequest(BaseModel):
    action: ExploreAction

    @field_validator("action")
    @classmethod
    def not_a_finish(cls, value: ExploreAction) -> ExploreAction:
        if isinstance(value, FinishAction):
            raise ValueError("end the session on its finish route, not with a finish action")
        return value


class LiveActionResult(BaseModel):
    index: int = Field(ge=0)
    ok: bool
    observation: str | None = Field(description="redacted snapshot of the page after the action")
    url: str | None
    error: str | None
    actions_left: int = Field(ge=0)
    console_errors: list[str]


class LiveTurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=LIVE_MESSAGE_MAX_CHARS)


class LiveTurnResult(BaseModel):
    index: int = Field(ge=0)
    answer: str | None
    tools: list[JsonValue]
    cards: list[JsonValue]
    error: str | None


class LiveCheckRequest(BaseModel):
    criteria: list[dict[str, JsonValue]] = Field(
        min_length=1,
        max_length=CRITERIA_MAX_COUNT,
        description="criteria of kind db, tool, text or judge, as in a goal",
    )


class LiveCheckResult(BaseModel):
    results: list[dict[str, JsonValue]]
    passed: bool | None = Field(description="null when a criterion could not be decided")


class LiveFinishRequest(BaseModel):
    claim: str | None = Field(default=None, min_length=1, max_length=CLAIM_MAX_CHARS)
    assertion: SnapshotAssertion | None = None
    save_as_scenario: bool = False
    scenario_title: str | None = Field(
        default=None, min_length=1, max_length=LIVE_SCENARIO_TITLE_MAX_CHARS
    )

    @model_validator(mode="after")
    def claim_carries_a_typed_assertion(self) -> Self:
        if (self.claim is None) != (self.assertion is None):
            raise ValueError("a claim and its typed assertion are sent together or not at all")
        return self
