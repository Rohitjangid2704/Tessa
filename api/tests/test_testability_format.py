import copy
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.testability import MAX_TESTABILITY_ITEMS, TestabilityItem
from tessa_api.services.schema_registry import SCHEMAS, build_schema_document
from tests.test_bundle_schema import minimal_manifest

UI_KEYS = {"label", "group", "order", "widget"}
ITEM_FIELDS = ["flow", "element", "problem", "where", "suggestion"]


def item(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "flow": "login_and_chat",
        "element": "clear chat button",
        "problem": "no_accessible_name",
        "where": "demo/tessa_demo/pages.py",
        "suggestion": "chat-clear-button",
    }
    return {**base, **changes}


def manifest_with(items: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = copy.deepcopy(minimal_manifest())
    manifest["testability"] = items
    return manifest


def generated_validator() -> Draft202012Validator:
    definition = next(entry for entry in SCHEMAS if entry.name == "bundle")
    return Draft202012Validator(build_schema_document(definition))


def test_the_section_is_optional_and_defaults_to_an_empty_list() -> None:
    assert BundleManifest.model_validate(minimal_manifest()).testability == []


def test_an_entry_with_every_field_is_valid_in_pydantic_and_in_the_generated_schema() -> None:
    manifest = manifest_with([item()])
    parsed = BundleManifest.model_validate(manifest)
    assert generated_validator().is_valid(manifest)
    assert parsed.testability[0].problem == "no_accessible_name"
    dumped = parsed.model_dump(mode="json", by_alias=True)
    assert dumped["testability"] == [item()]


def test_where_and_suggestion_are_optional() -> None:
    required = {"flow": "f", "element": "e", "problem": "no_stable_id"}
    parsed = TestabilityItem.model_validate(required)
    assert parsed.where is None
    assert parsed.suggestion is None


@pytest.mark.parametrize(
    "bad",
    [
        item(problem="ugly"),
        item(flow=""),
        item(flow="f" * 201),
        item(element=""),
        item(element="e" * 201),
        item(where="w" * 301),
        item(suggestion="s" * 301),
    ],
)
def test_a_bad_entry_is_rejected_by_pydantic_and_the_generated_schema_alike(
    bad: dict[str, Any],
) -> None:
    manifest = manifest_with([bad])
    assert not generated_validator().is_valid(manifest)
    with pytest.raises(ValidationError):
        BundleManifest.model_validate(manifest)


def test_a_missing_required_field_is_rejected() -> None:
    for field in ("flow", "element", "problem"):
        entry = item()
        del entry[field]
        with pytest.raises(ValidationError):
            BundleManifest.model_validate(manifest_with([entry]))


def test_at_most_one_hundred_entries_are_accepted() -> None:
    assert MAX_TESTABILITY_ITEMS == 100
    parsed = BundleManifest.model_validate(manifest_with([item()] * 100))
    assert len(parsed.testability) == 100
    too_many = manifest_with([item()] * 101)
    assert not generated_validator().is_valid(too_many)
    with pytest.raises(ValidationError):
        BundleManifest.model_validate(too_many)


def test_unknown_keys_inside_an_entry_are_kept() -> None:
    parsed = BundleManifest.model_validate(manifest_with([item(note="seen in the header")]))
    assert parsed.testability[0].model_extra == {"note": "seen in the header"}


def test_the_item_definition_carries_the_hints_every_manifest_property_needs() -> None:
    definition = next(entry for entry in SCHEMAS if entry.name == "bundle")
    document = build_schema_document(definition)
    schema = document["$defs"]["TestabilityItem"]
    assert schema["title"]
    assert schema["description"]
    assert list(schema["properties"]) == ITEM_FIELDS
    assert set(schema["required"]) == {"flow", "element", "problem"}
    orders = []
    for name, field in schema["properties"].items():
        assert field["title"], name
        assert field["description"], name
        assert field["examples"], name
        assert set(field["x-ui"]) == UI_KEYS, name
        assert field["x-ui"]["label"] == field["title"], name
        assert field["x-ui"]["group"] == "Testability", name
        orders.append(field["x-ui"]["order"])
    assert orders == [1, 2, 3, 4, 5]
    assert schema["properties"]["problem"]["x-ui"]["widget"] == "select"
    root = document["properties"]["testability"]
    assert root["maxItems"] == MAX_TESTABILITY_ITEMS
    assert root["items"] == {"$ref": "#/$defs/TestabilityItem"}
