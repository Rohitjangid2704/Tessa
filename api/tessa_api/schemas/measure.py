from pydantic import BaseModel, Field

CASE_TEXT_MAX_CHARS = 200
FAILING_CASES_SHOWN = 20


class CaseFailure(BaseModel):
    index: int = Field(ge=0, description="position of the case in its table, from 0")
    case: dict[str, str] = Field(description="the columns of the case, as text, cut when long")
    reason: str = Field(description="why the case did not pass, in one sentence")


class CaseMeasure(BaseModel):
    """What a scenario over a table of cases measured."""

    total: int = Field(ge=0, description="cases that ran")
    passed: int = Field(ge=0, description="cases that passed")
    rate: float = Field(ge=0, le=1, description="passed divided by total; 0 when none ran")
    min_rate: float | None = Field(
        ge=0, le=1, description="the pass threshold of the scenario, when it has one"
    )
    failing: list[CaseFailure] = Field(description=f"the first {FAILING_CASES_SHOWN} failing cases")
    failing_total: int = Field(ge=0, description="all failing cases, including those not listed")
