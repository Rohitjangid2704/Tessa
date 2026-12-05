from uuid import UUID

from pydantic import BaseModel, Field


class SetupItem(BaseModel):
    id: str = Field(description="stable id: bundle, environment, health or run")
    title: str
    done: bool
    detail: str = Field(description="what was found, in one sentence")
    next_step: str | None = Field(description="what to do next when the item is not done")


class InFlightItem(BaseModel):
    id: str = Field(description="stable id: findings_in_fix, scenarios_to_review or proposal_items")
    title: str
    count: int = Field(ge=0)
    next_step: str | None = Field(description="what to do about it when the count is above zero")


class SetupChecklist(BaseModel):
    target_id: UUID
    complete: bool = Field(description="true when every setup item is done")
    items: list[SetupItem]
    in_flight: list[InFlightItem] = Field(
        description="work that a session can pick up where the last one stopped"
    )
