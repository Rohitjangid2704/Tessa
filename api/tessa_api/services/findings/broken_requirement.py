import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import BundleRow, ScenarioRow
from tessa_api.schemas.enums import FindingClass, Severity
from tessa_api.schemas.model_calls import EMBED_MAX_TEXT_CHARS
from tessa_api.schemas.scenarios import ScenarioDryRun
from tessa_api.schemas.temporal import DedupeMatch, FindingCandidate, UpsertDecision
from tessa_api.services.findings.fingerprint import SIGNAL_LIMIT, compute_fingerprint
from tessa_api.services.findings.severity import RoleStanding, role_standing, severity_for
from tessa_api.services.findings.signals import compact_value, safe_text
from tessa_api.services.findings.upsert import UpsertOutcome, upsert_decisions
from tessa_api.services.grading_rules import clip_text
from tessa_api.services.seed_resolution import parse_stored_manifest

CHECK_BROKEN_REQUIREMENT = "broken_requirement"
TITLE_LIMIT = 200
STATEMENT_LIMIT = 300


@dataclass(frozen=True, slots=True)
class CriterionRef:
    id: str
    statement: str | None


@dataclass(frozen=True, slots=True)
class BrokenRequirement:
    scenario: ScenarioRow
    criteria: tuple[CriterionRef, ...]
    dry_run: ScenarioDryRun
    review_note: str | None
    severity: Severity


def broken_requirement_signal(scenario_id: uuid.UUID, criterion_ids: Sequence[str]) -> str:
    return f"broken requirement {','.join(sorted(set(criterion_ids)))} scenario {scenario_id}"


def broken_requirement_fingerprint(
    target_id: uuid.UUID, scenario_id: uuid.UUID, criterion_ids: Sequence[str]
) -> str:
    return compute_fingerprint(
        target_id,
        FindingClass.wrong_result,
        CHECK_BROKEN_REQUIREMENT,
        None,
        None,
        None,
        broken_requirement_signal(scenario_id, criterion_ids),
    )


def broken_requirement_severity(scenario: ScenarioRow, bundle: BundleRow | None) -> Severity:
    manifest = None if bundle is None else parse_stored_manifest(bundle)
    if manifest is None:
        return severity_for(FindingClass.wrong_result, None, RoleStanding.unknown)
    kinds = {item.id: item.kind for item in manifest.features}
    levels = {item.id: item.level for item in manifest.roles}
    kind = None if scenario.feature_id is None else kinds.get(scenario.feature_id)
    role = scenario.parsed.get("role")
    standing = role_standing(levels, role if isinstance(role, str) else None)
    return severity_for(FindingClass.wrong_result, kind, standing)


def finding_title(scenario_title: str, criterion_ids: Sequence[str]) -> str:
    many = len(criterion_ids) > 1
    noun = "Requirements" if many else "Requirement"
    verb = "are" if many else "is"
    listed = ", ".join(criterion_ids)
    return safe_text(f"{noun} {listed} {verb} broken: {scenario_title}", TITLE_LIMIT)


def criterion_json(criterion: CriterionRef) -> dict[str, JsonValue]:
    statement = criterion.statement
    return {
        "id": criterion.id,
        "statement": None if statement is None else safe_text(statement, STATEMENT_LIMIT),
    }


def expected_text(criteria: Sequence[CriterionRef]) -> str:
    return "; ".join(
        item.id if item.statement is None else f"{item.id}: {item.statement}" for item in criteria
    )


def evidence_of(claim: BrokenRequirement) -> dict[str, JsonValue]:
    verdict = claim.dry_run.verdict
    criteria: list[JsonValue] = [criterion_json(item) for item in claim.criteria]
    facts: dict[str, JsonValue] = {
        "check": CHECK_BROKEN_REQUIREMENT,
        "reason_code": verdict.reason_code,
        "scenario_title": claim.scenario.title,
        "family": claim.scenario.family,
        "criteria": criteria,
        "dry_run_status": verdict.status.value,
        "dry_run_reason": None if verdict.reason is None else safe_text(verdict.reason),
        "review_note": None if claim.review_note is None else safe_text(claim.review_note),
    }
    return {key: value for key, value in facts.items() if value is not None}


def broken_requirement_candidate(claim: BrokenRequirement) -> FindingCandidate:
    scenario = claim.scenario
    ids = [item.id for item in claim.criteria]
    signal = broken_requirement_signal(scenario.id, ids)
    title = finding_title(scenario.title, ids)
    verdict = claim.dry_run.verdict
    role = scenario.parsed.get("role")
    interface_id = scenario.parsed.get("interface_id")
    return FindingCandidate(
        fingerprint=broken_requirement_fingerprint(scenario.target_id, scenario.id, ids),
        finding_class=FindingClass.wrong_result,
        severity=claim.severity,
        title=title,
        invariant_id=None,
        scenario_id=scenario.id,
        run_scenario_id=claim.dry_run.run_scenario_id,
        step_id=None,
        attempt=None,
        feature_id=scenario.feature_id,
        interface_id=interface_id if isinstance(interface_id, str) else None,
        role=role if isinstance(role, str) else None,
        family=scenario.family,
        signal=clip_text(signal, SIGNAL_LIMIT),
        embedding_text=clip_text(
            f"{FindingClass.wrong_result.value}: {title}. {signal}", EMBED_MAX_TEXT_CHARS
        ),
        evidence=evidence_of(claim),
        expected=compact_value(expected_text(claim.criteria)),
        actual=compact_value(verdict.reason or f"the dry run ended {verdict.status.value}"),
    )


async def file_broken_requirement(session: AsyncSession, claim: BrokenRequirement) -> UpsertOutcome:
    candidate = broken_requirement_candidate(claim)
    decision = UpsertDecision(
        candidate=candidate,
        match=DedupeMatch(
            fingerprint=candidate.fingerprint,
            kind="new",
            finding_id=None,
            similarity=None,
            possible_duplicate_of=None,
        ),
    )
    return await upsert_decisions(session, claim.dry_run.run_id, [decision])
