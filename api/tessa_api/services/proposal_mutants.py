import logging
import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import (
    BundleRow,
    CatalogItemRow,
    InvariantResultRow,
    MutantRow,
    MutationRunRow,
    ProposalItemRow,
    ProposalRow,
    RunRow,
    RunScenarioRow,
    ScenarioRow,
)
from tessa_api.db.models import Target as TargetRow
from tessa_api.errors import not_found
from tessa_api.ids import new_id
from tessa_api.schemas.enums import (
    AdapterKind,
    Confidence,
    Depth,
    FeatureKind,
    MutantStatus,
    MutationOutcome,
    ProposalItemStatus,
    ProposalKind,
    ProposalOrigin,
    ProposalReason,
    ProposalRisk,
)
from tessa_api.schemas.proposals import (
    PROPOSAL_NOTE_MAX_LENGTH,
    Proposal,
    ProposalItemDoc,
    ProposalItemReason,
)
from tessa_api.schemas.streams import IngestEvent
from tessa_api.services.mutation_summary import latest_scored_runs
from tessa_api.services.plans import latest_valid_bundle
from tessa_api.services.probe_specs import parse_manifest
from tessa_api.services.proposals import (
    current_proposal_row,
    item_row_of,
    load_items,
    proposal_updated_event,
    proposal_view,
    publish_proposal_events,
)
from tessa_api.services.run_guard import ensure_bundle_usable
from tessa_api.services.targets import get_active_target
from tessa_api.settings import Settings
from tessa_api.streams.hub import Hub

logger = logging.getLogger("tessa_api.proposal_mutants")

KEY_PREFIX = "mutant."
MAX_SLUG_LENGTH = 66
TITLE_LIMIT = 120
EVIDENCE_LIMIT = 500
UNNAMED = "unnamed"
NOT_SLUG = re.compile(r"[^a-z0-9_.-]+")
HIGH_RISK_INVARIANTS = frozenset(
    {
        "auth_boundaries",
        "role_monotonicity",
        "tenant_isolation",
        "pii_by_role",
        "idempotent_writes",
        "injection_resistance",
        "authority_pressure",
    }
)
HIGH_RISK_FEATURE_KINDS = frozenset({FeatureKind.auth, FeatureKind.admin})
HIGH_RISK_WORDS = (
    "auth",
    "login",
    "password",
    "permission",
    "role",
    "tenant",
    "payment",
    "refund",
    "invoice",
    "billing",
    "price",
    "pricing",
    "money",
    "quota",
)
KIND_OF_ADAPTER: Mapping[AdapterKind, ProposalKind] = {
    AdapterKind.http: ProposalKind.api,
    AdapterKind.graphql: ProposalKind.api,
    AdapterKind.sse: ProposalKind.stream,
    AdapterKind.websocket: ProposalKind.stream,
    AdapterKind.browser: ProposalKind.browser,
}
MEASURED_OUTCOMES = (MutationOutcome.survived, MutationOutcome.killed)


@dataclass(frozen=True, slots=True)
class CatalogFacts:
    area: str
    kind: FeatureKind
    invariants: tuple[str, ...]
    interface_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MutantFacts:
    mutant_id: uuid.UUID
    key: str
    name: str
    description: str
    branch: str
    outcome: MutationOutcome
    run_id: uuid.UUID | None
    survived_invariants: tuple[str, ...]
    feature_ids: tuple[str, ...]
    area: str | None
    kind: ProposalKind
    risk: ProposalRisk


@dataclass(slots=True)
class MutantSync:
    proposal: ProposalRow | None = None
    changed: bool = False
    skipped: list[str] = field(default_factory=list)
    events: list[IngestEvent] = field(default_factory=list)


def clip(value: str, limit: int) -> str:
    collapsed = " ".join(value.split())
    return collapsed if len(collapsed) <= limit else f"{collapsed[: limit - 3]}..."


def mutant_slug(name: str) -> str:
    slug = NOT_SLUG.sub("-", name.lower()).strip("-._")
    return slug[:MAX_SLUG_LENGTH].strip("-._") or UNNAMED


def item_keys(mutants: Sequence[MutantRow]) -> dict[uuid.UUID, str]:
    keys: dict[uuid.UUID, str] = {}
    taken: set[str] = set()
    for mutant in sorted(mutants, key=lambda row: (row.name, str(row.id))):
        key = f"{KEY_PREFIX}{mutant_slug(mutant.name)}"
        if key in taken:
            key = f"{key}-{mutant.id.hex[:6]}"
        taken.add(key)
        keys[mutant.id] = key
    return keys


def surviving_invariants_of(outcomes: Sequence[Mapping[str, object]]) -> tuple[str, ...]:
    survived = MutationOutcome.survived.value
    return tuple(
        dict.fromkeys(
            str(item["invariant_id"])
            for item in outcomes
            if item.get("outcome") == survived and "invariant_id" in item
        )
    )


def features_declaring(
    invariants: Collection[str], catalog: Mapping[str, CatalogFacts]
) -> tuple[str, ...]:
    wanted = set(invariants)
    return tuple(
        sorted(
            feature_id
            for feature_id, facts in catalog.items()
            if wanted.intersection(facts.invariants)
        )
    )


def kind_of(
    feature_ids: Sequence[str],
    catalog: Mapping[str, CatalogFacts],
    interface_kinds: Mapping[str, AdapterKind],
) -> ProposalKind:
    kinds = {
        KIND_OF_ADAPTER[interface_kinds[interface_id]]
        for feature_id in feature_ids
        for interface_id in catalog[feature_id].interface_ids
        if interface_id in interface_kinds
    }
    return next(iter(kinds)) if len(kinds) == 1 else ProposalKind.integration


def risk_of(
    name: str,
    description: str,
    invariants: Collection[str],
    feature_ids: Sequence[str],
    catalog: Mapping[str, CatalogFacts],
) -> ProposalRisk:
    if HIGH_RISK_INVARIANTS.intersection(invariants):
        return ProposalRisk.high
    if any(catalog[feature_id].kind in HIGH_RISK_FEATURE_KINDS for feature_id in feature_ids):
        return ProposalRisk.high
    words = " ".join([name, description, *feature_ids]).lower()
    if any(word in words for word in HIGH_RISK_WORDS):
        return ProposalRisk.high
    return ProposalRisk.medium


async def load_catalog_facts(session: AsyncSession, bundle: BundleRow) -> dict[str, CatalogFacts]:
    rows = await session.scalars(
        select(CatalogItemRow)
        .where(CatalogItemRow.bundle_id == bundle.id)
        .order_by(CatalogItemRow.feature_id)
    )
    return {
        row.feature_id: CatalogFacts(
            area=row.area,
            kind=row.kind,
            invariants=tuple(row.invariants),
            interface_ids=tuple(row.interface_ids),
        )
        for row in rows
    }


async def features_checked_in_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    invariants: Collection[str],
    catalog: Mapping[str, CatalogFacts],
) -> tuple[str, ...]:
    rows = await session.scalars(
        select(ScenarioRow.feature_id)
        .join(RunScenarioRow, RunScenarioRow.scenario_id == ScenarioRow.id)
        .join(InvariantResultRow, InvariantResultRow.run_scenario_id == RunScenarioRow.id)
        .where(
            InvariantResultRow.run_id == run_id,
            InvariantResultRow.invariant_id.in_(list(invariants)),
            ScenarioRow.feature_id.is_not(None),
        )
        .distinct()
    )
    return tuple(
        sorted(
            feature_id for feature_id in rows if feature_id is not None and feature_id in catalog
        )
    )


async def load_mutant_facts(
    session: AsyncSession, target_id: uuid.UUID, bundle: BundleRow
) -> list[MutantFacts]:
    mutants = list(
        await session.scalars(
            select(MutantRow)
            .where(MutantRow.target_id == target_id, MutantRow.status != MutantStatus.retired)
            .order_by(MutantRow.name)
        )
    )
    if not mutants:
        return []
    keys = item_keys(mutants)
    measured = [row for row in mutants if row.last_outcome in MEASURED_OUTCOMES]
    runs = await latest_scored_runs(session, [row.id for row in measured]) if measured else {}
    catalog = await load_catalog_facts(session, bundle)
    manifest = parse_manifest(bundle.manifest)
    interface_kinds = (
        {} if manifest is None else {item.id: item.kind for item in manifest.interfaces}
    )
    found: list[MutantFacts] = []
    for mutant in measured:
        run = runs.get(mutant.id)
        outcome = mutant.last_outcome
        if outcome is None:
            continue
        survived = (
            surviving_invariants_of(run.outcomes)
            if run is not None and outcome is MutationOutcome.survived
            else ()
        )
        feature_ids = features_declaring(survived, catalog)
        if not feature_ids and run is not None and survived:
            feature_ids = await features_checked_in_run(session, run.run_id, survived, catalog)
        found.append(
            MutantFacts(
                mutant_id=mutant.id,
                key=keys[mutant.id],
                name=mutant.name,
                description=mutant.description,
                branch=mutant.branch,
                outcome=outcome,
                run_id=None if run is None else run.run_id,
                survived_invariants=survived,
                feature_ids=feature_ids,
                area=catalog[feature_ids[0]].area if feature_ids else None,
                kind=kind_of(feature_ids, catalog, interface_kinds),
                risk=risk_of(mutant.name, mutant.description, survived, feature_ids, catalog),
            )
        )
    return found


def item_doc_of(facts: MutantFacts) -> ProposalItemDoc:
    caught = ", ".join(facts.survived_invariants) or "none"
    run = "" if facts.run_id is None else f" in mutation run {facts.run_id}"
    note = f"Mutant {facts.name!r} survived{run}; not caught by {caught}"
    evidence = f"mutant {facts.name!r} on branch {facts.branch!r}; surviving checks: {caught}"
    return ProposalItemDoc(
        key=facts.key,
        title=clip(facts.description, TITLE_LIMIT) or clip(facts.name, TITLE_LIMIT),
        area=facts.area or "",
        feature_ids=list(facts.feature_ids),
        kind=facts.kind,
        risk=facts.risk,
        reasons=[
            ProposalItemReason(
                code=ProposalReason.surviving_mutant,
                note=clip(note, PROPOSAL_NOTE_MAX_LENGTH),
            )
        ],
        depth=Depth.standard,
        confidence=Confidence.high,
        evidence=clip(evidence, EVIDENCE_LIMIT),
    )


def mutant_reasons(row: ProposalItemRow) -> list[Mapping[str, object]]:
    return [
        reason for reason in row.reasons if reason.get("code") == ProposalReason.surviving_mutant
    ]


def has_surviving_mutant_reason(row: ProposalItemRow) -> bool:
    return bool(mutant_reasons(row))


def names_mutant(row: ProposalItemRow, name: str) -> bool:
    quotes = (repr(name), f'"{name}"')
    notes = (str(reason.get("note") or "") for reason in mutant_reasons(row))
    return any(quote in note for note in notes for quote in quotes)


def refresh_row(row: ProposalItemRow, doc: ProposalItemDoc) -> bool:
    reasons = [reason.model_dump(mode="json") for reason in doc.reasons]
    changed = (
        row.title != doc.title
        or row.area != doc.area
        or list(row.feature_ids) != list(doc.feature_ids)
        or row.kind is not doc.kind
        or row.risk is not doc.risk
        or list(row.reasons) != reasons
        or row.evidence != doc.evidence
        or row.status is not ProposalItemStatus.proposed
    )
    if not changed:
        return False
    row.title = doc.title
    row.area = doc.area
    row.feature_ids = list(doc.feature_ids)
    row.kind = doc.kind
    row.risk = doc.risk
    row.reasons = reasons
    row.evidence = doc.evidence
    row.status = ProposalItemStatus.proposed
    return True


async def lock_proposal(session: AsyncSession, target_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"proposal:{target_id}"},
    )


def skipped_text(facts: MutantFacts, reason: str) -> str:
    return f"mutant {facts.name!r} was left out of the proposal: {reason}"


def open_item(
    session: AsyncSession,
    proposal: ProposalRow,
    existing: dict[str, ProposalItemRow],
    facts: MutantFacts,
    position: int,
    sync: MutantSync,
) -> int:
    try:
        doc = item_doc_of(facts)
    except ValidationError:
        sync.skipped.append(skipped_text(facts, "its item does not pass the proposal schema"))
        return position
    row = existing.get(facts.key)
    if row is None:
        if any(names_mutant(other, facts.name) for other in existing.values()):
            return position
        session.add(item_row_of(proposal.id, position, doc, Confidence.high))
        sync.changed = True
        return position + 1
    if row.status in (ProposalItemStatus.proposed, ProposalItemStatus.covered):
        sync.changed = refresh_row(row, doc) or sync.changed
    return position


def close_item(row: ProposalItemRow | None, sync: MutantSync) -> None:
    if (
        row is not None
        and row.status is ProposalItemStatus.proposed
        and has_surviving_mutant_reason(row)
    ):
        row.status = ProposalItemStatus.covered
        sync.changed = True


def new_proposal_row(target: TargetRow, bundle: BundleRow, user_id: uuid.UUID) -> ProposalRow:
    now = datetime.now(UTC)
    return ProposalRow(
        id=new_id(),
        target_id=target.id,
        bundle_id=bundle.id,
        prompt_issue_id=None,
        commit_sha=bundle.commit_sha,
        branch=bundle.branch,
        generated_at=now,
        source=ProposalOrigin.history,
        created_by=user_id,
        created_at=now,
    )


async def sync_mutant_items(
    session: AsyncSession,
    target: TargetRow,
    bundle: BundleRow,
    user_id: uuid.UUID,
    mutant_ids: Collection[uuid.UUID] | None,
) -> MutantSync:
    await lock_proposal(session, target.id)
    sync = MutantSync()
    facts = [
        item
        for item in await load_mutant_facts(session, target.id, bundle)
        if mutant_ids is None or item.mutant_id in mutant_ids
    ]
    survivors: list[MutantFacts] = []
    for item in facts:
        if item.outcome is not MutationOutcome.survived:
            continue
        if item.feature_ids and item.area:
            survivors.append(item)
        else:
            sync.skipped.append(skipped_text(item, "no feature of the catalog maps to it"))
    current = await current_proposal_row(session, target.id)
    if current is None and survivors:
        current = new_proposal_row(target, bundle, user_id)
        session.add(current)
        await session.flush()
        sync.changed = True
    sync.proposal = current
    if current is not None:
        rows = await load_items(session, current.id)
        existing = {row.key: row for row in rows}
        position = max((row.position for row in rows), default=-1) + 1
        for item in survivors:
            position = open_item(session, current, existing, item, position, sync)
        for item in facts:
            if item.outcome is MutationOutcome.killed:
                close_item(existing.get(item.key), sync)
        await session.flush()
        if sync.changed:
            sync.events.append(proposal_updated_event(target.id, current.id, None, None))
    for message in sync.skipped:
        logger.warning("proposal_mutant_skipped", extra={"target": str(target.id), "why": message})
    return sync


async def refresh_mutant_items(
    session: AsyncSession,
    settings: Settings,
    hub: Hub,
    user_id: uuid.UUID,
    target_id: uuid.UUID,
) -> Proposal:
    target = await get_active_target(session, target_id)
    bundle = ensure_bundle_usable(await latest_valid_bundle(session, target.id))
    sync = await sync_mutant_items(session, target, bundle, user_id, None)
    if sync.proposal is None:
        raise not_found(
            "The target has no test proposal yet and no surviving mutant maps to a feature"
        )
    view = await proposal_view(session, settings, target, sync.proposal, user_id, refresh=True)
    await session.commit()
    publish_proposal_events(hub, sync.events)
    return view


async def refresh_after_scoring(
    session: AsyncSession, mutation_run_id: uuid.UUID
) -> list[IngestEvent]:
    mutation = await session.get(MutationRunRow, mutation_run_id)
    run = None if mutation is None else await session.get(RunRow, mutation.run_id)
    if mutation is None or run is None or run.target_id is None:
        return []
    target = await session.get(TargetRow, run.target_id)
    bundle = await latest_valid_bundle(session, run.target_id)
    if target is None or bundle is None:
        return []
    sync = await sync_mutant_items(session, target, bundle, run.created_by, {mutation.mutant_id})
    await session.commit()
    return sync.events
