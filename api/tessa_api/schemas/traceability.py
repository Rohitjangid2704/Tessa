from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.common import Verdict
from tessa_api.schemas.criteria import CriterionOrigin
from tessa_api.schemas.enums import ScenarioStatus


class TraceabilityScenario(BaseModel):
    scenario_id: UUID
    key: str | None = Field(description="authored id of the scenario; null when it has none")
    title: str
    status: ScenarioStatus
    broken_requirement: bool = Field(
        description="true when the scenario was accepted although the app breaks its criterion"
    )
    last_verdict: Verdict | None = Field(
        description="verdict of the latest finished suite or dry run of the scenario; null when "
        "it never ran"
    )
    last_run_id: UUID | None = Field(description="run of the last verdict; null when it never ran")


class TraceabilityCriterion(BaseModel):
    id: str = Field(description="stable id of the criterion in the bundle")
    feature_id: str
    statement: str
    origin: CriterionOrigin
    scenarios: list[TraceabilityScenario] = Field(
        description="scenarios that cite the criterion in proves; retired and rejected ones are "
        "left out"
    )


class CoverageNumbers(BaseModel):
    cells_total: int = Field(ge=0, description="cells of the baseline plan of the bundle")
    cells_covered: int = Field(
        ge=0, description="cells covered by any accepted scenario, as the coverage map counts"
    )
    cells_proving_criteria: int = Field(
        ge=0, description="covered cells with an accepted scenario that proves a criterion"
    )


class TraceabilityView(BaseModel):
    target_id: UUID
    bundle_id: UUID | None = Field(description="latest valid bundle; null when there is none")
    criteria: list[TraceabilityCriterion]
    criteria_without_scenarios: list[str] = Field(
        description="ids of the criteria no live scenario cites"
    )
    scenarios_without_criteria: list[TraceabilityScenario] = Field(
        description="accepted or in-review scenarios that are written from the code or cite "
        "no criterion"
    )
    coverage: CoverageNumbers
