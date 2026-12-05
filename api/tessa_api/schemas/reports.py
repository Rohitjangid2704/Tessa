from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.common import Probability, Timestamp
from tessa_api.schemas.enums import VerdictStatus
from tessa_api.schemas.findings import FindingSummary
from tessa_api.schemas.measure import CaseMeasure
from tessa_api.schemas.run_stats import RunDiff, RunStats, TierMix
from tessa_api.schemas.runs import Run, RunConfigSnapshot

REPORT_SCHEMA_VERSION = 1
REPORT_DIRECTORY_NAME = "reports"
REPORT_JSON_FILE_NAME = "report.json"
REPORT_HTML_FILE_NAME = "report.html"
REPORT_HTML_CONTENT_SECURITY_POLICY = "sandbox"
REPORT_HTML_CONTENT_TYPE_OPTIONS = "nosniff"


def report_html_content_disposition(run_id: UUID) -> str:
    return f'inline; filename="run-{run_id}.html"'


def report_relative_path(run_id: UUID, file_name: str) -> str:
    return f"{REPORT_DIRECTORY_NAME}/{run_id}/{file_name}"


class TrustBlock(BaseModel):
    """How far the verdicts of a run can be believed, in one place."""

    suite_power: Probability | None = Field(
        description="share of known bugs the suite kills; null when no mutant has run"
    )
    mutants: int = Field(ge=0, description="mutants the suite power is counted over")
    mutation_measured_at: Timestamp | None = Field(
        description="when the latest mutation run finished; null when none has"
    )
    judge_agreement: float | None = Field(
        ge=-1,
        le=1,
        description="Cohen's kappa of the judge against human labels, weighted by label count; "
        "null below the minimum label count",
    )
    judge_labels: int = Field(ge=0, description="human labels behind the judge agreement")
    verdicts_by_tier: TierMix = Field(description="verdicts by the tier that decided them")
    uncertain: int = Field(ge=0, description="verdicts that are still uncertain")
    pass_hat_k: Probability | None = Field(
        description="fraction of finished scenarios whose k attempts all passed"
    )
    flaky_rate: Probability | None = Field(
        description="fraction of finished scenarios with a flaky verdict"
    )


class MeasuredScenario(BaseModel):
    """A finished scenario over a table of cases, with what it measured."""

    scenario_id: UUID
    title: str
    verdict_status: VerdictStatus = Field(description="the verdict of the scenario in this run")
    measure: CaseMeasure


class RunReport(BaseModel):
    run: Run
    stats: RunStats
    findings: list[FindingSummary] = Field(
        description="findings that have an occurrence in this run"
    )
    diff: RunDiff | None = Field(
        description="verdict changes against the previous completed run of the plan; null when "
        "there is none"
    )
    config_snapshot: RunConfigSnapshot
    trust: TrustBlock = Field(description="how far the verdicts of this run can be believed")
    measured_scenarios: list[MeasuredScenario] = Field(
        default_factory=list,
        description="finished scenarios over a table of cases, with the measured rate and the "
        "failing cases; empty for a run without any",
    )
    generated_at: Timestamp
