from datetime import timedelta
from uuid import UUID

from pydantic import BaseModel, Field

EVALUATE_RUN_ORACLE_INVARIANTS_ACTIVITY = "evaluate_run_oracle_invariants"
ORACLE_INVARIANTS_START_TO_CLOSE = timedelta(seconds=120)


class EvaluateRunOracleInvariantsInput(BaseModel):
    run_id: UUID


class EvaluateRunOracleInvariantsResult(BaseModel):
    evaluated: int = Field(ge=0, description="rules the oracle answered, passing or violated")
    violated: int = Field(ge=0, description="rules whose oracle returned at least one row")
    unavailable: int = Field(
        ge=0, description="rules left uncertain or skipped, for example an unapproved oracle"
    )
