from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from tessa_api.schemas.criteria import AcceptanceCriterion


@dataclass(frozen=True, slots=True)
class FeatureCriterion:
    feature_id: str
    criterion: AcceptanceCriterion


def manifest_criteria(manifest: Mapping[str, Any] | None) -> list[FeatureCriterion]:
    if manifest is None:
        return []
    features = manifest.get("features")
    if not isinstance(features, list):
        return []
    found: dict[str, FeatureCriterion] = {}
    for feature in features:
        if not isinstance(feature, Mapping):
            continue
        feature_id = feature.get("id")
        criteria = feature.get("criteria")
        if not isinstance(feature_id, str) or not isinstance(criteria, list):
            continue
        for raw in criteria:
            try:
                criterion = AcceptanceCriterion.model_validate(raw)
            except ValidationError:
                continue
            found.setdefault(criterion.id, FeatureCriterion(feature_id, criterion))
    return list(found.values())


def string_items(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(item for item in raw if isinstance(item, str)))


def proves_of(parsed: Mapping[str, Any]) -> list[str]:
    return string_items(parsed.get("proves"))
