import copy
import json
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from tessa_api.schemas.bundle import BundleManifest, Invariant
from tessa_api.schemas.enums import FindingClass, VerdictStatus
from tessa_api.services.bundle_validator import BundleAnalysis, validate_bundle
from tessa_api.services.findings.candidates import (
    CandidateInputs,
    InvariantFailure,
    assemble_candidates,
)
from tessa_api.services.invariants.oracle_evidence import OracleEvidence
from tessa_api.services.manifest_loader import load_manifest
from tests.bundle_examples import example_manifest
from tests.bundle_fixtures import DEFAULT_TARGET_TOKEN, Files, gracie_like, mutate_manifest
from tests.support import API_ROOT

MANIFEST_LIMIT = 1024 * 1024
BUNDLE_SCHEMA_PATH = API_ROOT.parent / "schemas" / "bundle.v1.json"
RULE = "No order stays pending for more than a day"


def declaration(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "no_stuck_orders",
        "rule": RULE,
        "check": "oracle",
        "oracle": "open_maintenance",
        "params": {"stale_after_days": 1},
    }
    return {**base, **overrides}


def manifest_with(invariants: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = copy.deepcopy(example_manifest("gracie"))
    manifest["invariants"] = invariants
    return manifest


def failures(caught: pytest.ExceptionInfo[ValidationError]) -> list[tuple[str, tuple[Any, ...]]]:
    return [(error["type"], tuple(error["loc"])) for error in caught.value.errors()]


def test_an_oracle_rule_names_its_oracle_and_its_parameters() -> None:
    parsed = Invariant.model_validate(declaration())
    assert parsed.check == "oracle"
    assert parsed.oracle == "open_maintenance"
    assert parsed.params == {"stale_after_days": 1}
    assert parsed.model_extra == {}


def test_the_oracle_and_the_parameters_are_optional_for_the_other_checks() -> None:
    parsed = Invariant.model_validate({"id": "polite", "rule": "Be polite", "check": "probe"})
    assert parsed.oracle is None
    assert parsed.params == {}


def test_parameters_keep_their_scalar_types() -> None:
    values = {"days": 7, "ratio": 0.5, "status": "open", "strict": True}
    parsed = Invariant.model_validate(declaration(params=values))
    assert parsed.params == values
    assert type(parsed.params["strict"]) is bool
    assert type(parsed.params["days"]) is int


@pytest.mark.parametrize("params", [{"ids": [1, 2]}, {"nested": {"a": 1}}, {"missing": None}])
def test_parameters_that_are_not_scalars_are_refused(params: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Invariant.model_validate(declaration(params=params))


def test_an_empty_oracle_name_is_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        Invariant.model_validate(declaration(oracle=""))
    assert failures(caught) == [("string_too_short", ("oracle",))]


def test_an_oracle_rule_without_an_oracle_is_refused_at_the_check() -> None:
    manifest = manifest_with([declaration(oracle=None)])
    with pytest.raises(ValidationError) as caught:
        BundleManifest.model_validate(manifest)
    assert failures(caught) == [("invariant_oracle_missing", ("invariants", 0, "check"))]


def test_a_rule_with_another_check_needs_no_oracle() -> None:
    manifest = manifest_with([declaration(check="code", oracle=None, params={})])
    assert BundleManifest.model_validate(manifest).invariants[0].oracle is None


def test_a_manifest_with_oracle_rules_survives_a_dump_and_a_reload() -> None:
    parsed = BundleManifest.model_validate(manifest_with([declaration()]))
    dumped = parsed.model_dump(mode="json", by_alias=True)
    assert dumped["invariants"][0]["oracle"] == "open_maintenance"
    assert BundleManifest.model_validate(dumped) == parsed


def test_the_published_schema_describes_the_oracle_and_the_parameters() -> None:
    document = json.loads(BUNDLE_SCHEMA_PATH.read_text(encoding="utf-8"))
    properties = document["$defs"]["Invariant"]["properties"]
    assert set(properties) == {"id", "rule", "check", "oracle", "params"}
    orders = [schema["x-ui"]["order"] for schema in properties.values()]
    assert len(orders) == len(set(orders))
    for name in ("oracle", "params"):
        assert properties[name]["title"]
        assert properties[name]["description"]
        assert properties[name]["examples"]
        assert properties[name]["x-ui"]["group"] == "Invariants"


def analyse(files: Files, files_available: bool = True) -> BundleAnalysis:
    loaded = load_manifest(files["manifest.yaml"].decode("utf-8"), MANIFEST_LIMIT)
    return validate_bundle(loaded, files, files_available, MANIFEST_LIMIT)


def bundle_with(invariants: list[dict[str, Any]]) -> Files:
    def replace(document: dict[str, Any]) -> None:
        document["invariants"] = invariants

    return mutate_manifest(gracie_like(DEFAULT_TARGET_TOKEN), replace)


def pairs(problems: list[Any], code: str) -> list[tuple[str, str | None]]:
    return [(item.file, item.pointer) for item in problems if item.code == code]


def test_an_oracle_rule_naming_an_oracle_of_the_bundle_is_valid() -> None:
    analysis = analyse(bundle_with([declaration()]))
    assert analysis.errors == []
    assert analysis.valid


def test_an_oracle_the_bundle_does_not_have_is_an_error_at_the_oracle() -> None:
    analysis = analyse(bundle_with([declaration(oracle="no_such_oracle")]))
    assert not analysis.valid
    assert pairs(analysis.errors, "invariant_oracle_unknown") == [
        ("manifest.yaml", "/invariants/0/oracle")
    ]
    message = next(
        item.message for item in analysis.errors if item.code == "invariant_oracle_unknown"
    )
    assert "no_such_oracle" in message
    assert "no_stuck_orders" in message


def test_an_oracle_that_has_a_source_but_no_sidecar_is_unknown() -> None:
    files = {
        name: content
        for name, content in bundle_with([declaration()]).items()
        if name != "oracle/open_maintenance.yaml"
    }
    analysis = analyse(files)
    assert pairs(analysis.errors, "invariant_oracle_unknown") == [
        ("manifest.yaml", "/invariants/0/oracle")
    ]


def test_a_missing_oracle_is_reported_by_the_bundle_check_with_a_pointer() -> None:
    analysis = analyse(bundle_with([declaration(oracle=None)]))
    assert not analysis.valid
    assert pairs(analysis.errors, "invariant_oracle_missing") == [
        ("manifest.yaml", "/invariants/0/check")
    ]


def test_an_oracle_named_by_a_rule_of_another_check_is_only_a_warning() -> None:
    analysis = analyse(bundle_with([declaration(check="code")]))
    assert analysis.valid
    assert pairs(analysis.warnings, "invariant_oracle_ignored") == [
        ("manifest.yaml", "/invariants/0/oracle")
    ]


def test_a_pasted_manifest_is_not_checked_against_oracle_files() -> None:
    files = bundle_with([declaration(oracle="no_such_oracle")])
    analysis = analyse({"manifest.yaml": files["manifest.yaml"]}, files_available=False)
    assert analysis.valid


def candidate_inputs(
    failures_found: tuple[InvariantFailure, ...], target_id: uuid.UUID | None = None
) -> CandidateInputs:
    return CandidateInputs(
        target_id=target_id or uuid.UUID(int=1),
        scenarios=(),
        steps=(),
        invariant_failures=failures_found,
        violated_probes={},
        feature_kinds={},
        role_levels={},
        oracle_rules={"no_stuck_orders": RULE},
    )


def violation(rows: list[dict[str, Any]], count: int | None = None) -> InvariantFailure:
    return InvariantFailure(
        run_scenario_id=None,
        step_id=None,
        attempt=None,
        invariant_id="no_stuck_orders",
        status=VerdictStatus.fail,
        message=f"oracle open_maintenance returned {len(rows)} rows that break the rule",
        evidence=OracleEvidence(
            oracle="open_maintenance",
            row_count=count or len(rows),
            rows_truncated=False,
            rows=rows,
        ),
    )


def test_a_failed_oracle_rule_becomes_an_invariant_violation_with_the_rows_as_evidence() -> None:
    rows = [{"order_id": 7, "status": "pending"}, {"order_id": 9, "status": "pending"}]
    candidates = assemble_candidates(candidate_inputs((violation(rows),)))
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.finding_class is FindingClass.invariant_violation
    assert candidate.invariant_id == "no_stuck_orders"
    assert candidate.title == f"Invariant no_stuck_orders is violated: {RULE}"
    assert candidate.evidence["offending_rows"] == rows
    assert candidate.evidence["row_count"] == 2
    assert candidate.evidence["oracle"] == "open_maintenance"


def test_the_fingerprint_of_an_oracle_violation_stays_the_same_whatever_the_rows() -> None:
    first = assemble_candidates(candidate_inputs((violation([{"order_id": 7}]),)))
    second = assemble_candidates(candidate_inputs((violation([{"order_id": 8}, {"order_id": 9}]),)))
    assert first[0].fingerprint == second[0].fingerprint


def test_the_fingerprint_of_an_oracle_violation_differs_between_targets() -> None:
    failed = (violation([{"order_id": 7}]),)
    one = assemble_candidates(candidate_inputs(failed, uuid.UUID(int=1)))
    other = assemble_candidates(candidate_inputs(failed, uuid.UUID(int=2)))
    assert one[0].fingerprint != other[0].fingerprint


def test_repeated_violations_of_one_rule_make_one_candidate_that_counts_the_hits() -> None:
    twice = (violation([{"order_id": 7}]), violation([{"order_id": 7}, {"order_id": 8}]))
    candidates = assemble_candidates(candidate_inputs(twice))
    assert len(candidates) == 1
    assert candidates[0].evidence["hits"] == 2
    assert candidates[0].evidence["offending_rows"] == [{"order_id": 7}]
