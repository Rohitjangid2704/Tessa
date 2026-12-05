import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import ExplanationRow, FindingRow, ScenarioRow
from tessa_api.errors import ApiError
from tessa_api.schemas.enums import FindingStatus
from tessa_api.schemas.evidence_pack import (
    EvidenceExplanation,
    EvidenceFailure,
    EvidenceKnownGap,
    EvidencePack,
    evidence_pack_html_content_disposition,
)
from tessa_api.schemas.explanations import ExplanationFile, ExplanationStructured
from tessa_api.schemas.reports import (
    REPORT_HTML_CONTENT_SECURITY_POLICY,
    REPORT_HTML_CONTENT_TYPE_OPTIONS,
)
from tessa_api.services.findings.queries import (
    SEVERITY_RANK_EXPRESSION,
    FindingFilters,
    finding_conditions,
    waiver_name,
    waiver_user_ids,
)
from tessa_api.services.gate import decide_gate
from tessa_api.services.manifest_criteria import string_items
from tessa_api.services.question_answers import user_names
from tessa_api.services.run_stats import read_run_stats
from tessa_api.services.run_views import TERMINAL_RUN_STATUSES, get_run_row, to_run_with_link
from tessa_api.services.targets import get_target
from tessa_api.services.traceability import build_traceability
from tessa_api.services.trust import build_trust_block

CLOSED_STATUSES = (FindingStatus.resolved, FindingStatus.dismissed)


@dataclass(frozen=True, slots=True)
class ScenarioFacts:
    title: str
    proves: list[str]


def evidence_pack_not_ready() -> ApiError:
    return ApiError(
        409, "evidence_pack_not_ready", "The evidence pack is available once the run has finished"
    )


def evidence_pack_needs_target() -> ApiError:
    return ApiError(409, "evidence_pack_needs_target", "This run has no target to report on")


def evidence_pack_html_headers(run_id: uuid.UUID) -> dict[str, str]:
    return {
        "Content-Security-Policy": REPORT_HTML_CONTENT_SECURITY_POLICY,
        "X-Content-Type-Options": REPORT_HTML_CONTENT_TYPE_OPTIONS,
        "Content-Disposition": evidence_pack_html_content_disposition(run_id),
    }


async def failing_findings(session: AsyncSession, run_id: uuid.UUID) -> list[FindingRow]:
    conditions = finding_conditions(FindingFilters(run_id=run_id))
    rows = await session.scalars(
        select(FindingRow)
        .where(and_(*conditions), FindingRow.status.not_in(CLOSED_STATUSES))
        .order_by(SEVERITY_RANK_EXPRESSION.desc(), FindingRow.last_seen_at.desc(), FindingRow.id)
    )
    return list(rows)


async def known_gap_findings(session: AsyncSession, target_id: uuid.UUID) -> list[FindingRow]:
    rows = await session.scalars(
        select(FindingRow)
        .where(FindingRow.target_id == target_id, FindingRow.status == FindingStatus.known_gap)
        .order_by(FindingRow.first_seen_at, FindingRow.id)
    )
    return list(rows)


async def scenario_facts(
    session: AsyncSession, scenario_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ScenarioFacts]:
    if not scenario_ids:
        return {}
    rows = await session.execute(
        select(ScenarioRow.id, ScenarioRow.title, ScenarioRow.parsed["proves"]).where(
            ScenarioRow.id.in_(list(scenario_ids))
        )
    )
    return {
        scenario_id: ScenarioFacts(title=title, proves=string_items(proves))
        for scenario_id, title, proves in rows
    }


async def latest_structured_explanations(
    session: AsyncSession, finding_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ExplanationRow]:
    if not finding_ids:
        return {}
    rows = await session.scalars(
        select(ExplanationRow)
        .ext(distinct_on(ExplanationRow.finding_id))
        .where(
            ExplanationRow.finding_id.in_(list(finding_ids)),
            ExplanationRow.structured.is_not(None),
        )
        .order_by(
            ExplanationRow.finding_id, ExplanationRow.created_at.desc(), ExplanationRow.id.desc()
        )
    )
    return {row.finding_id: row for row in rows}


def file_label(file: ExplanationFile) -> str:
    return file.path if file.lines is None else f"{file.path}:{file.lines}"


def to_evidence_explanation(row: ExplanationRow | None) -> EvidenceExplanation | None:
    if row is None or row.structured is None:
        return None
    try:
        structured = ExplanationStructured.model_validate(row.structured)
    except ValidationError:
        return None
    return EvidenceExplanation(
        opinion=structured.opinion,
        root_cause=structured.root_cause,
        confidence=structured.confidence,
        files=[file_label(file) for file in structured.files],
        commit=structured.commit,
        text=row.text,
    )


def to_failure(
    row: FindingRow,
    scenarios: dict[uuid.UUID, ScenarioFacts],
    explanations: dict[uuid.UUID, ExplanationRow],
) -> EvidenceFailure:
    facts = None if row.scenario_id is None else scenarios.get(row.scenario_id)
    return EvidenceFailure(
        finding_id=row.id,
        title=row.title,
        finding_class=row.class_,
        severity=row.severity,
        status=row.status,
        scenario_title=None if facts is None else facts.title,
        criteria=[] if facts is None else facts.proves,
        explanation=to_evidence_explanation(explanations.get(row.id)),
    )


def to_known_gap(
    row: FindingRow, now: datetime, names: Mapping[uuid.UUID, str]
) -> EvidenceKnownGap:
    waived_until = row.waiver_expires_at
    return EvidenceKnownGap(
        finding_id=row.id,
        title=row.title,
        reason=row.known_gap_reason,
        waived_until=waived_until,
        waived_by=waiver_name(row, names),
        expired=waived_until is not None and waived_until <= now,
    )


async def build_evidence_pack(session: AsyncSession, run_id: uuid.UUID) -> EvidencePack:
    row = await get_run_row(session, run_id)
    if row.status not in TERMINAL_RUN_STATUSES:
        raise evidence_pack_not_ready()
    if row.target_id is None:
        raise evidence_pack_needs_target()
    generated_at = datetime.now(UTC)
    run = to_run_with_link(row, generated_at, None)
    target = await get_target(session, row.target_id)
    stats = await read_run_stats(session, row.id)
    failing = await failing_findings(session, row.id)
    scenarios = await scenario_facts(
        session, {item.scenario_id for item in failing if item.scenario_id is not None}
    )
    explanations = await latest_structured_explanations(session, [item.id for item in failing])
    gaps = await known_gap_findings(session, row.target_id)
    names = await user_names(session, waiver_user_ids(gaps))
    return EvidencePack(
        generated_at=generated_at,
        run=run,
        target_name=target.name,
        bundle_version=run.config_snapshot.bundle_version,
        gate=await decide_gate(session, row.id),
        trust=await build_trust_block(session, stats, row.target_id),
        traceability=await build_traceability(session, row.target_id),
        failures=[to_failure(item, scenarios, explanations) for item in failing],
        known_gaps=[to_known_gap(item, generated_at, names) for item in gaps],
    )
