import re
import uuid

from tessa_api.db.models import MutantRow
from tessa_api.schemas.enums import (
    AdapterKind,
    FeatureKind,
    MutationOutcome,
    ProposalKind,
    ProposalReason,
    ProposalRisk,
)
from tessa_api.schemas.proposals import PROPOSAL_KEY_PATTERN, PROPOSAL_NOTE_MAX_LENGTH
from tessa_api.services.proposal_mutants import (
    CatalogFacts,
    MutantFacts,
    features_declaring,
    item_doc_of,
    item_keys,
    kind_of,
    mutant_slug,
    risk_of,
    surviving_invariants_of,
)

CATALOG = {
    "billing.write.refund": CatalogFacts(
        area="Billing",
        kind=FeatureKind.write,
        invariants=("idempotent_writes",),
        interface_ids=("api",),
    ),
    "rooms.read.list": CatalogFacts(
        area="Rooms", kind=FeatureKind.read, invariants=("no_5xx",), interface_ids=("api", "web")
    ),
    "rooms.read.stream": CatalogFacts(
        area="Rooms", kind=FeatureKind.stream, invariants=(), interface_ids=("events",)
    ),
    "admin.admin.users": CatalogFacts(
        area="Admin", kind=FeatureKind.admin, invariants=(), interface_ids=()
    ),
}
INTERFACE_KINDS = {"api": AdapterKind.http, "web": AdapterKind.browser, "events": AdapterKind.sse}


def mutant_row(name: str) -> MutantRow:
    return MutantRow(id=uuid.uuid4(), name=name)


def facts(**changes: object) -> MutantFacts:
    base: dict[str, object] = {
        "mutant_id": uuid.uuid4(),
        "key": "mutant.refund-twice",
        "name": "refund-twice",
        "description": "Refunds the same payment twice",
        "branch": "mutants/refund-twice",
        "outcome": MutationOutcome.survived,
        "run_id": uuid.uuid4(),
        "survived_invariants": ("idempotent_writes",),
        "feature_ids": ("billing.write.refund",),
        "area": "Billing",
        "kind": ProposalKind.api,
        "risk": ProposalRisk.medium,
    }
    return MutantFacts(**{**base, **changes})  # type: ignore[arg-type]


def test_a_mutant_name_becomes_a_slug_that_fits_the_key_pattern() -> None:
    assert mutant_slug("Refund Twice!") == "refund-twice"
    assert mutant_slug("  ../Drop_tenant.filter ") == "drop_tenant.filter"
    assert mutant_slug("!!!") == "unnamed"
    assert len(mutant_slug("x" * 200)) == 66
    for name in ("Refund Twice!", "!!!", "x" * 200, "  ../Drop_tenant.filter "):
        key = f"mutant.{mutant_slug(name)}"
        assert re.fullmatch(PROPOSAL_KEY_PATTERN, key), key


def test_two_mutants_with_the_same_slug_get_different_stable_keys() -> None:
    first, second = mutant_row("Refund Twice"), mutant_row("refund-twice")
    keys = item_keys([first, second])
    assert keys[first.id] == "mutant.refund-twice"
    assert keys[second.id] != keys[first.id]
    assert keys[second.id].startswith("mutant.refund-twice-")
    assert re.fullmatch(PROPOSAL_KEY_PATTERN, keys[second.id])
    assert item_keys([second, first]) == keys


def test_a_key_made_from_the_longest_slug_still_fits_after_a_collision() -> None:
    first, second = mutant_row("x" * 200), mutant_row("x" * 201)
    keys = item_keys([first, second])
    assert len(set(keys.values())) == 2
    for key in keys.values():
        assert re.fullmatch(PROPOSAL_KEY_PATTERN, key), key


def test_only_the_surviving_invariants_of_a_run_are_read() -> None:
    outcomes = [
        {"invariant_id": "idempotent_writes", "outcome": "survived", "caught_by": []},
        {"invariant_id": "no_5xx", "outcome": "killed", "caught_by": []},
        {"invariant_id": "idempotent_writes", "outcome": "survived", "caught_by": []},
        {"outcome": "survived"},
    ]
    assert surviving_invariants_of(outcomes) == ("idempotent_writes",)


def test_features_are_the_catalog_features_that_declare_a_surviving_invariant() -> None:
    assert features_declaring(["idempotent_writes"], CATALOG) == ("billing.write.refund",)
    assert features_declaring(["idempotent_writes", "no_5xx"], CATALOG) == (
        "billing.write.refund",
        "rooms.read.list",
    )
    assert features_declaring(["tenant_isolation"], CATALOG) == ()
    assert features_declaring([], CATALOG) == ()


def test_the_kind_follows_the_interfaces_of_the_features_or_falls_back_to_integration() -> None:
    assert kind_of(["billing.write.refund"], CATALOG, INTERFACE_KINDS) is ProposalKind.api
    assert kind_of(["rooms.read.stream"], CATALOG, INTERFACE_KINDS) is ProposalKind.stream
    assert kind_of(["rooms.read.list"], CATALOG, INTERFACE_KINDS) is ProposalKind.integration
    assert kind_of(["admin.admin.users"], CATALOG, INTERFACE_KINDS) is ProposalKind.integration
    both = ["billing.write.refund", "rooms.read.stream"]
    assert kind_of(both, CATALOG, INTERFACE_KINDS) is ProposalKind.integration
    assert kind_of([], CATALOG, INTERFACE_KINDS) is ProposalKind.integration


def test_security_and_money_mutants_are_high_risk_and_the_rest_medium() -> None:
    name, description, listed = "Stale cache", "Serves an old list", ["rooms.read.list"]
    assert risk_of(name, description, ["no_5xx"], listed, CATALOG) is ProposalRisk.medium
    assert risk_of(name, description, ["tenant_isolation"], listed, CATALOG) is ProposalRisk.high
    assert risk_of(name, description, [], ["admin.admin.users"], CATALOG) is ProposalRisk.high
    assert (
        risk_of("Double refund", "Pays out twice", [], ["rooms.read.list"], CATALOG)
        is ProposalRisk.high
    )
    assert (
        risk_of("Quota off by one", "Allows one more", [], ["rooms.read.list"], CATALOG)
        is ProposalRisk.high
    )


def test_the_item_of_a_survivor_names_the_mutant_the_run_and_the_features() -> None:
    survivor = facts()
    doc = item_doc_of(survivor)
    assert doc.key == "mutant.refund-twice"
    assert doc.title == "Refunds the same payment twice"
    assert doc.area == "Billing"
    assert doc.feature_ids == ["billing.write.refund"]
    assert doc.kind is ProposalKind.api
    assert [reason.code for reason in doc.reasons] == [ProposalReason.surviving_mutant]
    note = doc.reasons[0].note or ""
    assert "'refund-twice'" in note
    assert str(survivor.run_id) in note
    assert "idempotent_writes" in note
    assert len(note) <= PROPOSAL_NOTE_MAX_LENGTH
    assert doc.evidence is not None
    assert "mutants/refund-twice" in doc.evidence


def test_a_long_description_is_cut_to_the_title_limit() -> None:
    doc = item_doc_of(facts(description="word " * 100))
    assert len(doc.title) <= 120
    assert doc.title.endswith("...")
