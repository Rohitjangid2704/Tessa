import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from pydantic import JsonValue

from tessa_api.schemas.bundle import Invariant
from tessa_api.schemas.enums import (
    InvariantPack,
    OracleApproval,
    SkipReason,
    VerdictStatus,
    VerdictTier,
)
from tessa_api.schemas.temporal import INVARIANTS_START_TO_CLOSE
from tessa_api.services.invariants.oracle_evidence import EVIDENCE_ROW_LIMIT, OracleEvidence
from tessa_worker.invariants.base import FULL_CONFIDENCE, clipped
from tessa_worker.invariants.contracts import InvariantOutcome

logger = logging.getLogger("tessa_worker.invariants")

ORACLE_NOT_APPROVED = "oracle_not_approved"
ORACLE_FAILED = "oracle_failed"
ORACLE_CHECK = "oracle"
ORACLE_TIMEOUT_MARGIN_SECONDS = 15.0
ORACLE_TIMEOUT_SECONDS = INVARIANTS_START_TO_CLOSE.total_seconds() - ORACLE_TIMEOUT_MARGIN_SECONDS
EVIDENCE_ROW_CHARS = 1000


@dataclass(frozen=True, slots=True)
class OracleRun:
    row_count: int
    rows: list[dict[str, JsonValue]]
    rows_truncated: bool
    error: str | None


class OracleRunner(Protocol):
    async def approval_of(self, name: str) -> OracleApproval | None: ...

    async def run(self, name: str, params: Mapping[str, JsonValue]) -> OracleRun: ...


def failed_run(error: str) -> OracleRun:
    return OracleRun(row_count=0, rows=[], rows_truncated=False, error=error)


def oracle_invariants_of(invariants: list[Invariant]) -> list[Invariant]:
    return [item for item in invariants if item.check == ORACLE_CHECK]


def is_not_approved(outcome: InvariantOutcome) -> bool:
    return outcome.message.startswith(f"{ORACLE_NOT_APPROVED}:")


def outcome_of(
    invariant: Invariant,
    status: VerdictStatus,
    message: str,
    evidence: OracleEvidence | None = None,
    skip_reason: SkipReason | None = None,
) -> InvariantOutcome:
    decided = status in {VerdictStatus.pass_, VerdictStatus.fail}
    return InvariantOutcome(
        invariant_id=invariant.id,
        pack=InvariantPack.target,
        status=status,
        tier=VerdictTier.code,
        confidence=FULL_CONFIDENCE if decided else None,
        message=clipped(message),
        skip_reason=skip_reason,
        step_id=None,
        signal=f"invariant {invariant.id} violated" if status is VerdictStatus.fail else None,
        evidence=evidence,
    )


def uncertain_outcome(invariant: Invariant, reason: str, detail: str) -> InvariantOutcome:
    return outcome_of(invariant, VerdictStatus.uncertain, f"{reason}: {detail}")


def cap_skipped_outcome(invariant: Invariant, cap: int) -> InvariantOutcome:
    return outcome_of(
        invariant,
        VerdictStatus.skipped,
        f"the run already evaluated oracle rules {cap} times, so this one was not evaluated",
        skip_reason=SkipReason.budget_exceeded,
    )


def bounded_row(row: dict[str, JsonValue]) -> dict[str, JsonValue]:
    text = json.dumps(row, ensure_ascii=False, default=str)
    if len(text) <= EVIDENCE_ROW_CHARS:
        return row
    return {"row": clipped(text, EVIDENCE_ROW_CHARS)}


def evidence_of(name: str, run: OracleRun) -> OracleEvidence:
    return OracleEvidence(
        oracle=name,
        row_count=run.row_count,
        rows_truncated=run.rows_truncated,
        rows=[bounded_row(row) for row in run.rows[:EVIDENCE_ROW_LIMIT]],
    )


def violation_text(name: str, run: OracleRun) -> str:
    if run.rows_truncated:
        amount = f"at least {run.row_count} rows"
    elif run.row_count == 1:
        amount = "1 row"
    else:
        amount = f"{run.row_count} rows"
    return f"oracle {name} returned {amount} that break the rule"


async def judged(invariant: Invariant, name: str, runner: OracleRunner) -> InvariantOutcome:
    approval = await runner.approval_of(name)
    if approval is None:
        return uncertain_outcome(
            invariant, ORACLE_FAILED, f"{name} is not an oracle of the bundle the run uses"
        )
    if approval is not OracleApproval.approved:
        return uncertain_outcome(
            invariant,
            ORACLE_NOT_APPROVED,
            f"oracle {name} is {approval.value}; only an approved oracle may decide a rule",
        )
    run = await runner.run(name, invariant.params)
    if run.error is not None:
        return uncertain_outcome(invariant, ORACLE_FAILED, f"oracle {name} failed: {run.error}")
    if run.row_count == 0:
        return outcome_of(
            invariant, VerdictStatus.pass_, f"oracle {name} returned no rows, so the rule holds"
        )
    return outcome_of(
        invariant, VerdictStatus.fail, violation_text(name, run), evidence_of(name, run)
    )


async def evaluate_oracle_invariant(
    invariant: Invariant,
    runner: OracleRunner,
    timeout_seconds: float = ORACLE_TIMEOUT_SECONDS,
) -> InvariantOutcome:
    name = invariant.oracle
    if name is None:
        return uncertain_outcome(invariant, ORACLE_FAILED, "the rule names no oracle")
    try:
        async with asyncio.timeout(timeout_seconds):
            return await judged(invariant, name, runner)
    except TimeoutError:
        return uncertain_outcome(
            invariant, ORACLE_FAILED, f"oracle {name} did not finish within {timeout_seconds:g}s"
        )
    except Exception as error:
        logger.warning(
            "oracle_invariant_failed",
            extra={"invariant_id": invariant.id, "error": type(error).__name__},
        )
        return uncertain_outcome(
            invariant, ORACLE_FAILED, f"oracle {name} failed with {type(error).__name__}"
        )
