from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from tessa_api.schemas.code_globs import MAX_CHANGED_PATH_CHARS, MAX_CHANGED_PATHS

DEFAULT_IMPACT_LIMIT = 40
MAX_IMPACT_LIMIT = 200

ChangedPath = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CHANGED_PATH_CHARS)
]


class ImpactRequest(BaseModel):
    paths: list[ChangedPath] = Field(
        min_length=1,
        max_length=MAX_CHANGED_PATHS,
        description="repository paths a change touched, as git prints them with forward slashes; "
        "for a rename list the old and the new path",
    )
    limit: int = Field(
        default=DEFAULT_IMPACT_LIMIT,
        ge=1,
        le=MAX_IMPACT_LIMIT,
        description="most scenario ids to return, smoke scenarios first",
    )


class ImpactFeature(BaseModel):
    feature_id: str
    matched_paths: list[str] = Field(
        description="changed paths that a code pattern of the feature matches"
    )


class ImpactResult(BaseModel):
    target_id: UUID
    bundle_id: UUID | None = Field(description="latest valid bundle; null when there is none")
    feature_ids: list[str] = Field(
        description="features whose code patterns match a changed path, in manifest order"
    )
    features: list[ImpactFeature]
    unmapped_paths: list[str] = Field(
        description="changed paths that no feature claims; empty when the bundle has no code "
        "patterns, see unscoped_reason"
    )
    scenario_ids: list[UUID] = Field(
        description="accepted scenarios to run, smoke scenarios first, at most limit; with "
        "fallback smoke_tier these are the smoke scenarios of every feature"
    )
    scenario_count_by_feature: dict[str, int] = Field(
        description="accepted runnable scenarios per selected feature, before the limit"
    )
    total_scenarios: int = Field(ge=0, description="scenarios found before the limit")
    truncated: bool = Field(description="true when the limit cut scenarios off")
    fallback: Literal["none", "smoke_tier"] = Field(
        description="smoke_tier when the bundle maps no code to features, so the caller should "
        "run the smoke tier instead of a subset"
    )
    unscoped_reason: str | None = Field(
        description="why the paths could not be mapped to features; null when they could"
    )
    note: str = Field(description="one sentence that sums the result up for a person")
