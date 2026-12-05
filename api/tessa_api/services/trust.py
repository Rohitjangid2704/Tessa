import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import MutantRow, MutationRunRow
from tessa_api.schemas.enums import CalibrationKind
from tessa_api.schemas.reports import TrustBlock
from tessa_api.schemas.run_stats import CostPercentiles, LatencyPercentiles, RunStats, TierMix
from tessa_api.services.calibration import judge_tallies, to_items
from tessa_api.services.calibration_math import weighted_mean_kappa
from tessa_api.services.mutation_summary import summarize_mutation

DEFAULT_MIN_LABELS = 30


def empty_stats() -> RunStats:
    """The stats of no run at all, for a trust block before the first run has finished."""
    return RunStats(
        k=1,
        pass_hat_k=None,
        flaky_rate=None,
        open_findings=0,
        families=[],
        invariants=[],
        latency_ms=LatencyPercentiles(p50=0, p90=0, p99=0),
        cost_usd=CostPercentiles(total=0, p50=0, p90=0),
        tiers=TierMix(code=0, laya=0, judge=0, human=0),
    )


async def last_mutation_finished_at(
    session: AsyncSession, target_id: uuid.UUID | None
) -> datetime | None:
    statement = select(func.max(MutationRunRow.finished_at)).join(
        MutantRow, MutantRow.id == MutationRunRow.mutant_id
    )
    if target_id is not None:
        statement = statement.where(MutantRow.target_id == target_id)
    return await session.scalar(statement)


async def build_trust_block(
    session: AsyncSession,
    stats: RunStats,
    target_id: uuid.UUID | None,
    min_labels: int = DEFAULT_MIN_LABELS,
) -> TrustBlock:
    mutation = await summarize_mutation(session, target_id)
    judges = to_items(await judge_tallies(session, target_id), CalibrationKind.judge, min_labels)
    return TrustBlock(
        suite_power=mutation.suite_power,
        mutants=mutation.total,
        mutation_measured_at=await last_mutation_finished_at(session, target_id),
        judge_agreement=weighted_mean_kappa((item.n_labels, item.kappa) for item in judges),
        judge_labels=sum(item.n_labels for item in judges),
        verdicts_by_tier=stats.tiers,
        uncertain=sum(family.uncertain for family in stats.families),
        pass_hat_k=stats.pass_hat_k,
        flaky_rate=stats.flaky_rate,
    )
