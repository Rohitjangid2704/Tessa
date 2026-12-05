import copy
from collections.abc import Callable, Mapping
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.criteria import AcceptanceCriterion
from tessa_api.schemas.enums import CriterionOriginKind
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.services.bundle_differ import BundleSnapshot, DiffResult, diff_bundles
from tessa_api.services.bundle_validator import BundleAnalysis, validate_bundle
from tessa_api.services.manifest_loader import load_manifest
from tessa_api.services.scenario_validator import build_scenario_view, validate_scenario_text
from tests.bundle_examples import example_manifest
from tests.bundle_fixtures import DEFAULT_TARGET_TOKEN, Files, gracie_like, mutate_manifest

MANIFEST_LIMIT = 1024 * 1024
FEATURE = "smart_log.read.open_maintenance"
SCENARIO_PATH = f"scenarios/{FEATURE}/open-issues.yaml"

Mutation = Callable[[dict[str, Any]], None]


def criterion(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "AC-1",
        "statement": "A manager sees only the rooms of their own property.",
        "origin": {"kind": "requirement", "ref": "docs/requirements/rooms.md#r-12"},
    }
    return {**base, **overrides}


def second_criterion() -> dict[str, Any]:
    return criterion(id="AC-2", statement="An empty list says so and is not an error.")


def failures(caught: pytest.ExceptionInfo[ValidationError]) -> list[tuple[str, tuple[Any, ...]]]:
    return [(error["type"], tuple(error["loc"])) for error in caught.value.errors()]


def manifest_with(criteria_by_feature: Mapping[int, list[dict[str, Any]]]) -> dict[str, Any]:
    manifest = copy.deepcopy(example_manifest("gracie"))
    for index, criteria in criteria_by_feature.items():
        manifest["features"][index]["criteria"] = copy.deepcopy(criteria)
    return manifest


def test_a_criterion_has_an_id_a_statement_and_an_origin() -> None:
    parsed = AcceptanceCriterion.model_validate(criterion())
    assert parsed.id == "AC-1"
    assert parsed.origin.kind is CriterionOriginKind.requirement
    assert parsed.origin.ref == "docs/requirements/rooms.md#r-12"
    assert parsed.origin.by is None


@pytest.mark.parametrize("identifier", ["A", "AC-1", "rooms.list.empty", "r_1", "9", "a" * 64])
def test_ids_of_the_allowed_shape_are_accepted(identifier: str) -> None:
    assert AcceptanceCriterion.model_validate(criterion(id=identifier)).id == identifier


@pytest.mark.parametrize("identifier", ["", "-AC", ".AC", "has space", "a/b", "a" * 65])
def test_ids_of_another_shape_are_refused(identifier: str) -> None:
    with pytest.raises(ValidationError) as caught:
        AcceptanceCriterion.model_validate(criterion(id=identifier))
    assert failures(caught) == [("string_pattern_mismatch", ("id",))]


def test_the_statement_is_stripped_and_must_not_be_empty() -> None:
    stripped = AcceptanceCriterion.model_validate(criterion(statement="  Spaced out.  "))
    assert stripped.statement == "Spaced out."
    with pytest.raises(ValidationError) as caught:
        AcceptanceCriterion.model_validate(criterion(statement="   "))
    assert failures(caught) == [("string_too_short", ("statement",))]


def test_the_statement_has_a_ceiling_of_five_hundred_characters() -> None:
    assert AcceptanceCriterion.model_validate(criterion(statement="x" * 500))
    with pytest.raises(ValidationError) as caught:
        AcceptanceCriterion.model_validate(criterion(statement="x" * 501))
    assert failures(caught) == [("string_too_long", ("statement",))]


@pytest.mark.parametrize("kind", ["requirement", "user_story", "ticket"])
def test_origins_other_than_answers_need_no_person(kind: str) -> None:
    parsed = AcceptanceCriterion.model_validate(criterion(origin={"kind": kind, "ref": "X-1"}))
    assert parsed.origin.kind.value == kind


def test_an_answer_names_the_person_who_gave_it() -> None:
    with pytest.raises(ValidationError) as caught:
        AcceptanceCriterion.model_validate(criterion(origin={"kind": "answer", "ref": "q-7"}))
    assert failures(caught) == [("criterion_missing_person", ("origin", "by"))]
    answered = AcceptanceCriterion.model_validate(
        criterion(origin={"kind": "answer", "ref": "q-7", "by": "A. Reviewer"})
    )
    assert answered.origin.by == "A. Reviewer"


def test_an_unknown_origin_kind_is_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        AcceptanceCriterion.model_validate(criterion(origin={"kind": "hunch"}))
    assert failures(caught) == [("enum", ("origin", "kind"))]


def test_unknown_keys_inside_a_criterion_are_kept() -> None:
    parsed = AcceptanceCriterion.model_validate(criterion(priority="must"))
    assert parsed.model_dump(mode="json")["priority"] == "must"


def test_a_feature_without_criteria_has_an_empty_list() -> None:
    parsed = BundleManifest.model_validate(example_manifest("gracie"))
    assert all(feature.criteria == [] for feature in parsed.features)


def test_criteria_sit_on_features_and_keep_their_order() -> None:
    parsed = BundleManifest.model_validate(manifest_with({0: [criterion(), second_criterion()]}))
    assert [item.id for item in parsed.features[0].criteria] == ["AC-1", "AC-2"]
    dumped = parsed.model_dump(mode="json", by_alias=True)
    assert dumped["features"][0]["criteria"][1]["origin"]["kind"] == "requirement"


def test_a_criterion_id_is_unique_in_the_whole_manifest() -> None:
    manifest = manifest_with({0: [criterion()], 2: [criterion(statement="Another statement.")]})
    with pytest.raises(ValidationError) as caught:
        BundleManifest.model_validate(manifest)
    assert failures(caught) == [("duplicate_criterion", ("features", 2, "criteria", 0, "id"))]


def test_a_duplicate_inside_one_feature_is_reported_too() -> None:
    manifest = manifest_with({1: [criterion(), criterion()]})
    with pytest.raises(ValidationError) as caught:
        BundleManifest.model_validate(manifest)
    assert failures(caught) == [("duplicate_criterion", ("features", 1, "criteria", 1, "id"))]


def test_an_answer_without_a_person_is_an_error_at_its_place_in_the_manifest() -> None:
    manifest = manifest_with({0: [criterion(origin={"kind": "answer", "ref": "q-7"})]})
    with pytest.raises(ValidationError) as caught:
        BundleManifest.model_validate(manifest)
    assert failures(caught) == [
        ("criterion_missing_person", ("features", 0, "criteria", 0, "origin", "by"))
    ]


def test_a_feature_holds_at_most_one_hundred_criteria() -> None:
    criteria = [criterion(id=f"AC-{number}") for number in range(101)]
    with pytest.raises(ValidationError) as caught:
        BundleManifest.model_validate(manifest_with({0: criteria}))
    assert failures(caught) == [("too_long", ("features", 0, "criteria"))]


def scenario(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": 1,
        "title": "Staff lists open issues",
        "family": "smart-log",
        "role": "staff",
        "interface_id": "chat_sse",
        "steps": [{"adapter": "http", "request": {"method": "GET", "path": "/issues"}}],
    }
    return {**base, **overrides}


def test_a_scenario_without_either_field_stays_valid_with_defaults() -> None:
    parsed = ScenarioDoc.model_validate(scenario())
    assert parsed.proves == []
    assert parsed.from_code is False
    dumped = parsed.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert dumped["proves"] == []
    assert dumped["from_code"] is False


def test_a_scenario_lists_the_criteria_it_proves() -> None:
    parsed = ScenarioDoc.model_validate(scenario(proves=["AC-1", "AC-2"]))
    assert parsed.proves == ["AC-1", "AC-2"]
    assert ScenarioDoc.model_validate(scenario(from_code=True)).from_code is True


def test_proving_criteria_and_being_written_from_code_exclude_each_other() -> None:
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(proves=["AC-1"], from_code=True))
    assert failures(caught) == [("scenario_source_conflict", ("from_code",))]


def test_a_criterion_is_cited_once_per_scenario() -> None:
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(proves=["AC-1", "AC-2", "AC-1"]))
    assert failures(caught) == [("duplicate_criterion_reference", ("proves", 2))]


def test_a_cited_id_must_have_the_shape_of_a_criterion_id() -> None:
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(proves=["not an id"]))
    assert failures(caught) == [("string_pattern_mismatch", ("proves", 0))]


def scenario_manifest() -> dict[str, Any]:
    return {
        "roles": [{"id": "staff"}],
        "interfaces": [{"id": "chat_sse", "kind": "sse"}],
        "features": [
            {
                "id": "rooms.read.list",
                "interfaces": ["chat_sse"],
                "roles": ["staff"],
                "criteria": [criterion(), second_criterion()],
            }
        ],
    }


def validated(**overrides: Any) -> Any:
    view = build_scenario_view(scenario_manifest(), [])
    text = yaml.safe_dump(scenario(feature_id="rooms.read.list", **overrides), sort_keys=False)
    return validate_scenario_text(text, view)


def test_a_scenario_that_proves_a_declared_criterion_is_valid_without_warnings() -> None:
    check = validated(proves=["AC-1"])
    assert check.validation.errors == []
    assert check.validation.warnings == []
    assert check.parsed is not None
    assert check.parsed["proves"] == ["AC-1"]
    assert check.parsed["from_code"] is False


def test_a_criterion_of_another_feature_of_the_same_bundle_can_be_cited() -> None:
    manifest = scenario_manifest()
    manifest["features"].append({"id": "other.read.thing", "criteria": [criterion(id="OT-1")]})
    text = yaml.safe_dump(scenario(feature_id="rooms.read.list", proves=["OT-1"]), sort_keys=False)
    check = validate_scenario_text(text, build_scenario_view(manifest, []))
    assert check.validation.valid is True


def test_citing_a_criterion_the_manifest_does_not_declare_is_an_error() -> None:
    check = validated(proves=["AC-1", "AC-99"])
    assert check.validation.valid is False
    issue = check.validation.errors[0]
    assert (issue.code, issue.pointer) == ("unknown_criterion", "/proves/1")
    assert "AC-99" in issue.message


def test_every_cited_id_is_unknown_when_the_bundle_has_no_manifest() -> None:
    text = yaml.safe_dump(scenario(proves=["AC-1"]), sort_keys=False)
    check = validate_scenario_text(text, build_scenario_view(None, []))
    assert "unknown_criterion" in [issue.code for issue in check.validation.errors]


def test_a_scenario_with_no_source_gets_a_warning_and_stays_valid() -> None:
    check = validated()
    assert check.validation.valid is True
    assert [(issue.code, issue.pointer) for issue in check.validation.warnings] == [
        ("scenario_without_source", "/proves")
    ]


def test_a_scenario_written_from_the_code_needs_no_warning() -> None:
    check = validated(from_code=True)
    assert check.validation.valid is True
    assert check.validation.warnings == []
    assert check.parsed is not None
    assert check.parsed["from_code"] is True


def test_a_synthetic_scenario_needs_no_source() -> None:
    view = build_scenario_view(scenario_manifest(), [])
    text = yaml.safe_dump(scenario(synthetic=True, family="invariant"), sort_keys=False)
    check = validate_scenario_text(text, view)
    assert check.validation.valid is True
    assert check.validation.warnings == []


def test_both_sources_in_one_scenario_is_an_error_with_a_pointer() -> None:
    check = validated(proves=["AC-1"], from_code=True)
    assert check.validation.valid is False
    assert check.document is None
    assert [(issue.code, issue.pointer) for issue in check.validation.errors] == [
        ("scenario_source_conflict", "/from_code")
    ]


def analyse(files: Mapping[str, bytes], files_available: bool = True) -> BundleAnalysis:
    loaded = load_manifest(files["manifest.yaml"].decode("utf-8"), MANIFEST_LIMIT)
    return validate_bundle(loaded, files, files_available, MANIFEST_LIMIT)


def bundle_with_criteria(extra: Mapping[str, bytes] | None = None) -> Files:
    def add(document: dict[str, Any]) -> None:
        document["features"][0]["criteria"] = [criterion(), second_criterion()]

    files = mutate_manifest(gracie_like(DEFAULT_TARGET_TOKEN), add)
    files.update(extra or {})
    return files


def scenario_file(*proves: str) -> bytes:
    document = scenario(feature_id=FEATURE, proves=list(proves))
    return yaml.safe_dump(document, sort_keys=False).encode("utf-8")


def codes_of(problems: list[Any], code: str) -> list[Any]:
    return [problem for problem in problems if problem.code == code]


def test_criteria_without_a_scenario_each_get_a_warning_at_the_criterion() -> None:
    analysis = analyse(bundle_with_criteria())
    assert analysis.valid
    warnings = codes_of(analysis.warnings, "criterion_without_scenario")
    assert [(item.file, item.pointer) for item in warnings] == [
        ("manifest.yaml", "/features/0/criteria/0"),
        ("manifest.yaml", "/features/0/criteria/1"),
    ]
    assert "AC-1" in warnings[0].message


def test_a_criterion_proven_by_a_scenario_of_the_bundle_gets_no_warning() -> None:
    files = bundle_with_criteria({SCENARIO_PATH: scenario_file("AC-1")})
    analysis = analyse(files)
    assert analysis.valid
    warnings = codes_of(analysis.warnings, "criterion_without_scenario")
    assert [item.pointer for item in warnings] == ["/features/0/criteria/1"]


def test_a_bundle_whose_criteria_are_all_proven_has_no_such_warning() -> None:
    files = bundle_with_criteria({SCENARIO_PATH: scenario_file("AC-1", "AC-2")})
    analysis = analyse(files)
    assert analysis.valid
    assert codes_of(analysis.warnings, "criterion_without_scenario") == []


def test_a_scenario_citing_an_unknown_criterion_is_an_error_at_the_scenario() -> None:
    files = bundle_with_criteria({SCENARIO_PATH: scenario_file("AC-1", "AC-404")})
    analysis = analyse(files)
    assert not analysis.valid
    errors = codes_of(analysis.errors, "unknown_criterion")
    assert [(item.file, item.pointer) for item in errors] == [(SCENARIO_PATH, "/proves/1")]
    assert "AC-404" in errors[0].message
    assert errors[0].line is not None


def test_a_scenario_citing_a_criterion_in_a_bundle_without_criteria_is_an_error() -> None:
    files = dict(gracie_like(DEFAULT_TARGET_TOKEN))
    files[SCENARIO_PATH] = scenario_file("AC-1")
    analysis = analyse(files)
    assert [item.code for item in analysis.errors] == ["unknown_criterion"]


def test_scenarios_that_cite_nothing_do_not_matter_to_the_criteria_checks() -> None:
    files = bundle_with_criteria({SCENARIO_PATH: scenario_file()})
    analysis = analyse(files)
    assert analysis.valid
    assert len(codes_of(analysis.warnings, "criterion_without_scenario")) == 2


def test_an_unreadable_scenario_file_hides_the_missing_scenario_warnings() -> None:
    files = bundle_with_criteria({SCENARIO_PATH: b"title: [unclosed\n"})
    analysis = analyse(files)
    assert analysis.valid
    assert codes_of(analysis.warnings, "criterion_without_scenario") == []


def test_a_pasted_manifest_without_files_gives_no_scenario_warnings() -> None:
    files = {"manifest.yaml": bundle_with_criteria()["manifest.yaml"]}
    analysis = analyse(files, files_available=False)
    assert analysis.valid
    assert analysis.warnings == []


def test_duplicate_criterion_ids_make_the_bundle_invalid() -> None:
    def duplicate(document: dict[str, Any]) -> None:
        document["features"][0]["criteria"] = [criterion()]
        document["features"][1]["criteria"] = [criterion()]

    analysis = analyse(mutate_manifest(gracie_like(DEFAULT_TARGET_TOKEN), duplicate))
    assert not analysis.valid
    errors = codes_of(analysis.errors, "duplicate_criterion")
    assert [(item.file, item.pointer) for item in errors] == [
        ("manifest.yaml", "/features/1/criteria/0/id")
    ]


def test_an_answer_without_a_person_makes_the_bundle_invalid() -> None:
    def unsigned(document: dict[str, Any]) -> None:
        document["features"][0]["criteria"] = [criterion(origin={"kind": "answer", "ref": "q-1"})]

    analysis = analyse(mutate_manifest(gracie_like(DEFAULT_TARGET_TOKEN), unsigned))
    assert not analysis.valid
    errors = codes_of(analysis.errors, "criterion_missing_person")
    assert [item.pointer for item in errors] == ["/features/0/criteria/0/origin/by"]


def snapshot_with(mutation: Mutation | None) -> BundleSnapshot:
    manifest = copy.deepcopy(example_manifest("gracie"))
    if mutation is not None:
        mutation(manifest)
    return BundleSnapshot(manifest=manifest)


def changed_fields(result: DiffResult) -> list[tuple[str, list[str]]]:
    return [(item.feature_id, item.fields_changed) for item in result.features]


def test_the_bundle_diff_reports_a_changed_criterion_on_its_feature() -> None:
    def add(manifest: dict[str, Any]) -> None:
        manifest["features"][0]["criteria"] = [criterion()]

    def reword(manifest: dict[str, Any]) -> None:
        manifest["features"][0]["criteria"] = [criterion(statement="Reworded statement.")]

    expected = [(FEATURE, ["criteria"])]
    added = diff_bundles(snapshot_with(add), snapshot_with(None))
    assert changed_fields(added) == expected
    reworded = diff_bundles(snapshot_with(reword), snapshot_with(add))
    assert changed_fields(reworded) == expected
    unchanged = diff_bundles(snapshot_with(add), snapshot_with(add))
    assert unchanged.features == []


def test_the_order_of_criteria_does_not_show_up_as_a_change() -> None:
    def forward(manifest: dict[str, Any]) -> None:
        manifest["features"][0]["criteria"] = [criterion(), second_criterion()]

    def backward(manifest: dict[str, Any]) -> None:
        manifest["features"][0]["criteria"] = [second_criterion(), criterion()]

    result = diff_bundles(snapshot_with(forward), snapshot_with(backward))
    assert result.features == []
