from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.common import Timestamp
from tessa_api.schemas.enums import (
    Confidence,
    ExplanationOpinion,
    FindingClass,
    FindingStatus,
    Severity,
)
from tessa_api.schemas.gate_decision import GateDecision
from tessa_api.schemas.reports import TrustBlock
from tessa_api.schemas.runs import Run
from tessa_api.schemas.traceability import TraceabilityView

EVIDENCE_PACK_SCHEMA_VERSION = 1


def evidence_pack_html_content_disposition(run_id: UUID) -> str:
    return f'inline; filename="run-{run_id}-evidence-pack.html"'


class EvidenceExplanation(BaseModel):
    opinion: ExplanationOpinion = Field(
        description="what the evidence says is wrong: the app, the scenario, the harness, or "
        "unknown"
    )
    root_cause: str
    confidence: Confidence
    files: list[str] = Field(
        description="files the cause lives in, as path or path:lines, from the repository root"
    )
    commit: str | None = Field(description="commit that introduced the defect; null when unknown")
    text: str = Field(description="the explanation as it was written")


class EvidenceFailure(BaseModel):
    finding_id: UUID
    title: str
    finding_class: FindingClass
    severity: Severity
    status: FindingStatus
    scenario_title: str | None = Field(
        description="title of the scenario that found it; null for a finding without a scenario"
    )
    criteria: list[str] = Field(description="ids of the criteria that scenario proves")
    explanation: EvidenceExplanation | None = Field(
        description="latest structured explanation; null when none has been recorded"
    )


class EvidenceKnownGap(BaseModel):
    finding_id: UUID
    title: str
    reason: str | None = Field(
        description="why the failure is accepted; null only for a gap recorded before a reason "
        "was required"
    )
    waived_until: Timestamp | None = Field(
        description="the day the waiver ends; null when the gap has no expiry"
    )
    waived_by: str | None = Field(description="name of the person who granted the waiver")
    expired: bool = Field(description="true when the waiver has ended, so it no longer waives")


class EvidencePack(BaseModel):
    """Everything that supports a release decision, for one finished run."""

    schema_version: int = Field(
        default=EVIDENCE_PACK_SCHEMA_VERSION, ge=1, description="version of this document"
    )
    generated_at: Timestamp
    run: Run
    target_name: str
    bundle_version: int | None = Field(
        description="version of the bundle the run ran against; null for a run without one"
    )
    gate: GateDecision = Field(description="what the gate decides for this run, with its reasons")
    trust: TrustBlock = Field(description="how far the verdicts of this run can be believed")
    traceability: TraceabilityView = Field(
        description="criteria, the scenarios that prove them and their latest verdicts"
    )
    failures: list[EvidenceFailure] = Field(
        description="findings with an occurrence in this run that are neither resolved nor "
        "dismissed"
    )
    known_gaps: list[EvidenceKnownGap] = Field(
        description="all known gaps of the target, not only those seen in this run"
    )
