from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from tessa_api.schemas.common import Timestamp
from tessa_api.schemas.enums import FindingClass, Severity
from tessa_api.schemas.gate import GatePolicy

GATE_EXIT_PASS = 0
GATE_EXIT_FAIL = 1
GATE_EXIT_UNCERTAIN = 2


class GateStatus(StrEnum):
    pass_ = "pass"
    fail = "fail"
    uncertain = "uncertain"


class GateItem(BaseModel):
    scenario_id: UUID | None = Field(
        description="scenario behind the item; null for run-level items"
    )
    run_scenario_id: UUID | None = Field(
        description="scenario execution behind the item; null when the item has none"
    )
    finding_id: UUID | None = Field(
        description="finding behind the item; null when the scenario has no finding yet"
    )
    title: str
    finding_class: FindingClass | None = Field(description="null for run-level items")
    severity: Severity | None = Field(description="null for run-level items")
    reason: str = Field(description="plain text: why the item sits in its list")
    waived_until: Timestamp | None = Field(description="set on waived items only")
    waived_by: str | None = Field(description="name of the person who waived; waived items only")


class GateDecision(BaseModel):
    run_id: UUID
    status: GateStatus
    exit_code: int = Field(
        ge=GATE_EXIT_PASS,
        le=GATE_EXIT_UNCERTAIN,
        description="0 pass, 1 fail, 2 uncertain: the exit code of the commit gate script",
    )
    blocked: list[GateItem] = Field(description="items that make the gate fail")
    advisory: list[GateItem] = Field(description="failures the policy only advises on")
    waived: list[GateItem] = Field(description="failures of known gaps with a valid waiver")
    shadowed: list[GateItem] = Field(
        description="items of scenarios or targets still in shadow; they never block"
    )
    uncertain: list[GateItem] = Field(description="verdicts that could not be decided")
    policy: GatePolicy = Field(description="the policy the decision was made under")
    summary: str = Field(description="one plain sentence")
