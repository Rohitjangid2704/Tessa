from pydantic import BaseModel, Field, JsonValue

ORACLE_EVALUATION_CAP = 200
EVIDENCE_ROW_LIMIT = 5


class OracleEvidence(BaseModel):
    oracle: str = Field(description="name of the oracle that returned the rows")
    row_count: int = Field(ge=1, description="rows the oracle returned, at most the row cap")
    rows_truncated: bool = Field(description="true when the oracle had more rows than it keeps")
    rows: list[dict[str, JsonValue]] = Field(
        max_length=EVIDENCE_ROW_LIMIT,
        description="the first rows that break the rule, already redacted",
    )
