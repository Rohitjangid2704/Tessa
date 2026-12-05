import asyncio
import logging
from collections.abc import Collection, Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tessa_api.db.models import InvariantResultRow
from tessa_api.db.session import SessionFactory
from tessa_api.schemas.bundle import Feature, Invariant
from tessa_api.schemas.enums import FeatureKind, VerdictStatus
from tessa_api.schemas.steps import HttpStepRequest
from tessa_api.services.invariants.oracle_evidence import ORACLE_EVALUATION_CAP
from tessa_worker.invariants.contracts import InvariantOutcome, InvariantStep
from tessa_worker.invariants.oracle import (
    OracleRunner,
    cap_skipped_outcome,
    evaluate_oracle_invariant,
    is_not_approved,
)
from tessa_worker.invariants.results import new_result_row

logger = logging.getLogger("tessa_worker.invariants")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def changes_state(step: InvariantStep) -> bool:
    request = step.request
    return isinstance(request, HttpStepRequest) and request.method.upper() not in SAFE_METHODS


def is_write_scenario(feature: Feature | None, steps: Sequence[InvariantStep]) -> bool:
    if feature is not None and feature.kind is FeatureKind.write:
        return True
    return any(changes_state(step) for step in steps)


def after_write_budget(used: int, declared: int, cap: int = ORACLE_EVALUATION_CAP) -> int:
    return max(cap - declared - used, 0)


def end_of_run_budget(used: int, cap: int = ORACLE_EVALUATION_CAP) -> int:
    return max(cap - used, 0)


def split_by_budget(
    declared: Sequence[Invariant], done: Collection[str], budget: int
) -> tuple[list[Invariant], list[Invariant]]:
    pending = [item for item in declared if item.id not in done]
    return pending[:budget], pending[budget:]


def result_row_of(
    run_id: UUID, run_scenario_id: UUID | None, outcome: InvariantOutcome
) -> InvariantResultRow:
    return new_result_row(
        run_id=run_id,
        run_scenario_id=run_scenario_id,
        step_id=None,
        attempt=None,
        invariant_id=outcome.invariant_id,
        pack=outcome.pack,
        status=outcome.status,
        tier=outcome.tier,
        confidence=outcome.confidence,
        message=outcome.message,
        skip_reason=outcome.skip_reason,
        ordinal=0,
        evidence=outcome.evidence,
    )


async def scope_state(
    session_factory: SessionFactory,
    run_id: UUID,
    run_scenario_id: UUID | None,
    invariant_ids: Sequence[str],
) -> tuple[set[str], int]:
    scope = (
        InvariantResultRow.run_scenario_id.is_(None)
        if run_scenario_id is None
        else InvariantResultRow.run_scenario_id == run_scenario_id
    )
    async with session_factory() as session:
        done = await session.scalars(
            select(InvariantResultRow.invariant_id).where(
                InvariantResultRow.run_id == run_id,
                InvariantResultRow.invariant_id.in_(invariant_ids),
                InvariantResultRow.attempt.is_(None),
                scope,
            )
        )
        used = await session.scalar(
            select(func.count()).where(
                InvariantResultRow.run_id == run_id,
                InvariantResultRow.invariant_id.in_(invariant_ids),
                InvariantResultRow.status != VerdictStatus.skipped,
            )
        )
        return set(done), used or 0


async def store_new_rows(
    session_factory: SessionFactory, rows: Sequence[InvariantResultRow]
) -> list[InvariantResultRow]:
    if not rows:
        return []
    async with session_factory() as session:
        known = set(
            await session.scalars(
                select(InvariantResultRow.id).where(
                    InvariantResultRow.id.in_([row.id for row in rows])
                )
            )
        )
        fresh = [row for row in rows if row.id not in known]
        session.add_all(fresh)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.info("oracle_invariant_results_already_stored")
            return []
    return fresh


async def check_oracle_invariants(
    session_factory: SessionFactory,
    runner: OracleRunner,
    run_id: UUID,
    declared: Sequence[Invariant],
    run_scenario_id: UUID | None,
) -> list[InvariantResultRow]:
    final = run_scenario_id is None
    ids = [item.id for item in declared]
    done, used = await scope_state(session_factory, run_id, run_scenario_id, ids)
    budget = end_of_run_budget(used) if final else after_write_budget(used, len(declared))
    chosen, over_budget = split_by_budget(declared, done, budget)
    outcomes = list(
        await asyncio.gather(*(evaluate_oracle_invariant(item, runner) for item in chosen))
    )
    if final:
        outcomes.extend(cap_skipped_outcome(item, ORACLE_EVALUATION_CAP) for item in over_budget)
    else:
        outcomes = [outcome for outcome in outcomes if not is_not_approved(outcome)]
    rows = [result_row_of(run_id, run_scenario_id, outcome) for outcome in outcomes]
    return await store_new_rows(session_factory, rows)
