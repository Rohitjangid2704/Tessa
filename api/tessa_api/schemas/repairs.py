from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.common import Timestamp
from tessa_api.schemas.enums import ScenarioStatus, StepFailureCode


class RepairedFrom(BaseModel):
    scenario_id: UUID
    version: int = Field(ge=1, description="version of the scenario that failed")
    run_id: UUID = Field(description="run in which the scenario failed")
    step_index: int = Field(ge=0, description="position of the failing step from 0")
    selector: str = Field(description="the element the failing step looked for")
    failure_code: StepFailureCode
    reason: str | None = Field(description="short reason the run gave; null when it gave none")


class RepairCandidate(BaseModel):
    scenario_id: UUID
    title: str
    version: int = Field(ge=1, description="version of the scenario the failing run executed")
    feature_ids: list[str]
    authored_id: str | None = Field(
        description="the id of the scenario file in the bundle; null for a scenario written "
        "in the web app"
    )
    source_path: str | None = Field(
        description="path of the scenario file in the bundle it was last imported from, such as "
        "scenarios/auth.login.staff/login.yaml; null when unknown"
    )
    run_id: UUID
    run_scenario_id: UUID
    attempt: int = Field(ge=0, description="the last attempt of the scenario in that run")
    step_id: UUID
    step_index: int = Field(ge=0, description="position of the failing step from 0")
    step_label: str
    failure_code: StepFailureCode
    selector: str = Field(description="the element the failing step looked for")
    reason: str | None = Field(description="short reason the run gave; null when it gave none")
    page_url: str | None = Field(description="address of the page when the step failed")
    last_passing_run_id: UUID | None = Field(
        description="most recent earlier run in which the scenario passed; null when none"
    )
    failed_at: Timestamp
    age_seconds: int = Field(ge=0, description="seconds since the failing run finished")


class RepairCandidateList(BaseModel):
    items: list[RepairCandidate]
    runs_considered: int = Field(ge=0, description="finished suite runs that were read")


class RepairLinkCreate(BaseModel):
    run_id: UUID = Field(description="the run in which the scenario failed on a missing element")
    step_index: int = Field(ge=0, description="position of the failing step from 0")


class RepairLink(BaseModel):
    scenario_id: UUID
    version: int = Field(ge=1, description="the new version that waits for review")
    status: ScenarioStatus
    repaired_from: RepairedFrom
