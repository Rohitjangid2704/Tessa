from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from tessa_api.schemas.bundle import ENV_NAME_PATTERN
from tessa_api.schemas.common import (
    BudgetState,
    RunCounters,
    Timestamp,
    Verdict,
    Viewport,
)
from tessa_api.schemas.enums import (
    BrowserSessionStatus,
    Effort,
    ModelRole,
    PromptTemplateName,
    RunKind,
    RunScenarioStatus,
    RunStatus,
    RunTrigger,
    ScheduleTier,
    SkipReason,
)
from tessa_api.schemas.mutants import DeployedMarker
from tessa_api.schemas.plans import PlanCreate
from tessa_api.schemas.steps import StepSummary

SUBSET_MAX_SCENARIOS = 50
BASE_URL_OVERRIDE_MAX_LENGTH = 500
COMMIT_SHA_PATTERN = r"^[0-9a-fA-F]{7,64}$"
OVERLAY_MAX_ENTRIES = 50
OVERLAY_NAME_MAX_LENGTH = 100
OVERLAY_VALUE_MAX_LENGTH = 8192
HTTP_SCHEMES = frozenset({"http", "https"})

OverlayName = Annotated[
    str,
    StringConstraints(pattern=ENV_NAME_PATTERN, min_length=1, max_length=OVERLAY_NAME_MAX_LENGTH),
]
OverlayValue = Annotated[str, StringConstraints(min_length=1, max_length=OVERLAY_VALUE_MAX_LENGTH)]


def is_origin_only(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme in HTTP_SCHEMES
        and bool(parts.hostname)
        and "@" not in parts.netloc
        and parts.path in ("", "/")
        and "?" not in url
        and "#" not in url
        and port != 0
    )


class ClockSnapshot(BaseModel):
    mode: Literal["pinned", "real"] = Field(description="pinned through a target hook or real")
    at: Timestamp = Field(description="the moment every today parameter of the run resolves to")


class ModelSnapshot(BaseModel):
    model: str = Field(description="model name used for the role")
    effort: Effort = Field(description="reasoning effort used for the role")


class RunConfigSnapshot(BaseModel):
    bundle_id: UUID | None = Field(
        description="bundle the run runs against; null only for an import run, which has no "
        "bundle until it has created one"
    )
    bundle_version: int | None = Field(ge=1, description="version of that bundle; null with it")
    bundle_hash: str | None = Field(description="content hash of that bundle; null with it")
    seed_hash: str | None = Field(description="null until Stage 3")
    clock: ClockSnapshot | None = Field(description="null until Stage 3")
    models: dict[ModelRole, ModelSnapshot] | None = Field(description="null until Stage 4")
    probe_bank_version: str | None = Field(description="null until Stage 4")
    prompt_template_versions: dict[PromptTemplateName, int] = Field(
        description="prompt template versions the run depends on"
    )
    scenario_versions: dict[UUID, int] = Field(
        description="version of every scenario of the run, pinned at the end of planning"
    )
    base_url_override: str | None = Field(
        default=None,
        description="address that replaced the origin of the target URL variables: the mutant of "
        "a mutation run or the deployment of a preview run; null for other runs",
    )
    marker: DeployedMarker | None = Field(
        default=None,
        description="route and text the run read on the deployment before it started; null when "
        "the run did not ask for the check",
    )
    commit_sha: str | None = Field(
        default=None,
        description="commit the tested deployment was built from, as the caller stated it; null "
        "when not stated",
    )
    environment_overlay_names: list[str] | None = Field(
        default=None,
        description="names of the environment variables this run took from its own overlay "
        "instead of the target; the values are stored encrypted and never shown. Null when the "
        "run has no overlay",
    )
    schedule_id: UUID | None = Field(
        default=None,
        description="schedule that started the run, through its cron or run-now; null for runs "
        "nobody scheduled",
    )
    schedule_tier: ScheduleTier | None = Field(
        default=None,
        description="tier of that schedule; commit runs the smoke scenarios only, grades with "
        "code and Laya and stops after TESSA_COMMIT_TIER_MAX_MINUTES",
    )
    scenario_ids: list[UUID] | None = Field(
        default=None,
        description="scenarios a subset run was asked to run and nothing else; null for a "
        "run of a plan. A subset run skips the synthetic invariant scenarios and the API fuzz "
        "family",
    )
    bundle_commit: str | None = Field(
        default=None,
        description="commit the bundle was produced from, when its manifest names one",
    )


class RunCreate(BaseModel):
    plan_id: UUID | None = Field(default=None, description="saved plan to run")
    plan: PlanCreate | None = Field(
        default=None, description="inline plan; the server saves it with saved=false"
    )
    scenario_ids: list[UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=SUBSET_MAX_SCENARIOS,
        description="run exactly these accepted scenarios of target_id, at smoke depth, once "
        "each; exclusive with plan_id and plan",
    )
    target_id: UUID | None = Field(
        default=None, description="target of the scenarios; required with scenario_ids"
    )
    max_concurrency: int | None = Field(
        default=None, ge=1, description="scenarios run at once; capped by the server"
    )
    reset_seed: bool = Field(
        default=False,
        description="true resets the seed before the run asserts its hash; Stage 3",
    )
    base_url_override: str | None = Field(
        default=None,
        max_length=BASE_URL_OVERRIDE_MAX_LENGTH,
        description="origin of a deployment, such as a pull request preview, that replaces the "
        "origin of the target URL variables for this run; http or https, no path, query or "
        "credentials, and never a production address",
    )
    marker: DeployedMarker | None = Field(
        default=None,
        description="route that proves which build is deployed; the run reads it before it "
        "starts, on base_url_override or on the target's own address, and fails with "
        "marker_mismatch when the text is missing",
    )
    commit_sha: str | None = Field(
        default=None,
        pattern=COMMIT_SHA_PATTERN,
        description="commit the deployment was built from, 7 to 64 hex characters; recorded in "
        "the config snapshot",
    )
    environment_overlay: dict[OverlayName, OverlayValue] | None = Field(
        default=None,
        max_length=OVERLAY_MAX_ENTRIES,
        repr=False,
        description="values for variables the bundle declares, used for this run in place of the "
        "target's, such as the DSN of the preview's own database; stored encrypted",
    )

    @field_validator("base_url_override")
    @classmethod
    def override_is_an_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        origin = value.strip()
        if not is_origin_only(origin):
            raise ValueError(
                "base_url_override must be an http or https origin without path, query or "
                "credentials"
            )
        parts = urlsplit(origin)
        return f"{parts.scheme}://{parts.netloc.lower()}"

    @field_validator("commit_sha")
    @classmethod
    def commit_is_lowercase(cls, value: str | None) -> str | None:
        return None if value is None else value.lower()

    @model_validator(mode="after")
    def names_exactly_one_selection(self) -> Self:
        if self.scenario_ids is not None:
            if self.plan_id is not None or self.plan is not None:
                raise ValueError("scenario_ids cannot be combined with plan_id or plan")
            if self.target_id is None:
                raise ValueError("target_id is required with scenario_ids")
            self.scenario_ids = list(dict.fromkeys(self.scenario_ids))
            return self
        if self.target_id is not None:
            raise ValueError("target_id is only used together with scenario_ids")
        if (self.plan_id is None) == (self.plan is None):
            raise ValueError("send exactly one of plan_id, plan and scenario_ids")
        return self


class RunSummary(BaseModel):
    id: UUID
    kind: RunKind
    target_id: UUID | None
    plan_id: UUID | None
    status: RunStatus
    counters: RunCounters
    budget: BudgetState
    read_only: bool
    started_at: Timestamp | None
    finished_at: Timestamp | None
    created_at: Timestamp


class Run(RunSummary):
    trigger: RunTrigger
    bundle_id: UUID | None = Field(
        description="bundle the run runs against; for a finished import run the bundle it "
        "created, null until then"
    )
    config_snapshot: RunConfigSnapshot
    event_head_seq: int = Field(ge=0, description="highest persisted event seq of the run")
    workflow_id: str
    temporal_ui_url: str | None = Field(description="link to the workflow in the Temporal UI")
    stop_requested_at: Timestamp | None = Field(
        description="when POST /runs/{run_id}/stop was requested; null until then"
    )
    created_by: UUID


class RunSummaryPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None
    total: int | None


class RunScenarioSummary(BaseModel):
    id: UUID
    scenario_id: UUID
    title: str
    family: str
    role: str
    interface_id: str
    status: RunScenarioStatus
    verdict: Verdict | None
    attempts_total: int = Field(ge=1)
    attempts_done: int = Field(ge=0)
    duration_ms: int | None


class RunScenarioAttempt(BaseModel):
    attempt: int = Field(ge=0, description="attempt number from 0")
    status: RunScenarioStatus
    verdict: Verdict | None


class RunScenario(RunScenarioSummary):
    attempts: list[RunScenarioAttempt]
    steps: list[StepSummary]
    scenario_yaml: str = Field(description="the scenario version this run executed")
    skip_reason: SkipReason | None = Field(description="set when the status is skipped")


class RunScenarioPage(BaseModel):
    items: list[RunScenarioSummary]
    next_cursor: str | None
    total: int | None


class BrowserSession(BaseModel):
    id: UUID
    run_scenario_id: UUID
    scenario_title: str
    attempt: int = Field(ge=0)
    status: BrowserSessionStatus
    viewport: Viewport
    last_url: str | None
    has_recording: bool
    has_trace: bool
    started_at: Timestamp
    ended_at: Timestamp | None


class BrowserSessionList(BaseModel):
    items: list[BrowserSession]
