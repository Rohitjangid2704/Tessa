import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import ScenarioRow
from tessa_api.schemas.code_globs import code_glob_problem
from tessa_api.schemas.enums import ScenarioOrigin, ScenarioStatus
from tessa_api.schemas.impact import ImpactFeature, ImpactResult
from tessa_api.services.plans import latest_valid_bundle
from tessa_api.services.targets import get_target

ANY_DEPTH = "**"
NO_BUNDLE_REASON = "The target has no valid bundle, so no feature says which code implements it"
NO_CODE_REASON = (
    "No feature of the bundle lists code patterns, so the changed files cannot be mapped to "
    "features"
)


@dataclass(frozen=True, slots=True)
class CodeGlob:
    pattern: str
    segments: tuple[str, ...]
    literal: bool
    prefix: str | None

    def matches(self, path: str) -> bool:
        if self.literal:
            return path == self.pattern
        if self.prefix is not None:
            return not self.prefix or path == self.prefix or path.startswith(f"{self.prefix}/")
        return segments_match(self.segments, path.split("/"))


@dataclass(frozen=True, slots=True)
class FeatureClaim:
    feature_id: str
    globs: tuple[CodeGlob, ...]


@dataclass(frozen=True, slots=True)
class PathMapping:
    matched: dict[str, list[str]]
    unmapped: list[str]


@dataclass(frozen=True, slots=True)
class CandidateScenario:
    id: uuid.UUID
    feature_id: str
    smoke: bool
    title: str


def has_wildcard(text: str) -> bool:
    return "*" in text or "?" in text


def compile_glob(pattern: str) -> CodeGlob:
    segments = tuple(pattern.split("/"))
    if not has_wildcard(pattern):
        return CodeGlob(pattern, segments, literal=True, prefix=None)
    *head, last = segments
    plain_directory = last == ANY_DEPTH and not any(has_wildcard(part) for part in head)
    prefix = "/".join(head) if plain_directory else None
    return CodeGlob(pattern, segments, literal=False, prefix=prefix)


def segment_matches(pattern: str, text: str) -> bool:
    pattern_at = text_at = 0
    star = -1
    mark = 0
    while text_at < len(text):
        if pattern_at < len(pattern) and pattern[pattern_at] == "*":
            star = pattern_at
            mark = text_at
            pattern_at += 1
        elif pattern_at < len(pattern) and pattern[pattern_at] in ("?", text[text_at]):
            pattern_at += 1
            text_at += 1
        elif star != -1:
            pattern_at = star + 1
            mark += 1
            text_at = mark
        else:
            return False
    while pattern_at < len(pattern) and pattern[pattern_at] == "*":
        pattern_at += 1
    return pattern_at == len(pattern)


def segments_match(pattern: Sequence[str], path: Sequence[str]) -> bool:
    pattern_at = path_at = 0
    star = -1
    mark = 0
    while path_at < len(path):
        if pattern_at < len(pattern) and pattern[pattern_at] == ANY_DEPTH:
            star = pattern_at
            mark = path_at
            pattern_at += 1
        elif pattern_at < len(pattern) and segment_matches(pattern[pattern_at], path[path_at]):
            pattern_at += 1
            path_at += 1
        elif star != -1:
            pattern_at = star + 1
            mark += 1
            path_at = mark
        else:
            return False
    while pattern_at < len(pattern) and pattern[pattern_at] == ANY_DEPTH:
        pattern_at += 1
    return pattern_at == len(pattern)


def glob_matches(pattern: str, path: str) -> bool:
    return code_glob_problem(pattern) is None and compile_glob(pattern).matches(path)


def normalise_paths(paths: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in paths:
        path = raw.strip()
        while path.startswith("./"):
            path = path[2:]
        if path:
            seen.setdefault(path, None)
    return list(seen)


def feature_claims(manifest: Mapping[str, Any] | None) -> list[FeatureClaim]:
    features = (manifest or {}).get("features")
    claims: list[FeatureClaim] = []
    claimed: set[str] = set()
    for feature in features if isinstance(features, list) else []:
        if not isinstance(feature, Mapping) or not isinstance(feature.get("id"), str):
            continue
        if feature["id"] in claimed:
            continue
        claimed.add(feature["id"])
        patterns = feature.get("code")
        globs = dict.fromkeys(
            item
            for item in (patterns if isinstance(patterns, list) else [])
            if isinstance(item, str) and code_glob_problem(item) is None
        )
        if globs:
            claims.append(FeatureClaim(feature["id"], tuple(compile_glob(item) for item in globs)))
    return claims


def manifest_feature_ids(manifest: Mapping[str, Any] | None) -> list[str]:
    features = (manifest or {}).get("features")
    ids: dict[str, None] = {}
    for feature in features if isinstance(features, list) else []:
        if isinstance(feature, Mapping) and isinstance(feature.get("id"), str):
            ids.setdefault(feature["id"], None)
    return list(ids)


def map_paths(claims: Sequence[FeatureClaim], paths: Sequence[str]) -> PathMapping:
    matched: dict[str, list[str]] = {}
    claimed: set[str] = set()
    for claim in claims:
        hits = [path for path in paths if any(glob.matches(path) for glob in claim.globs)]
        if hits:
            matched[claim.feature_id] = hits
            claimed.update(hits)
    return PathMapping(matched=matched, unmapped=[path for path in paths if path not in claimed])


def choose_scenarios(
    candidates: Sequence[CandidateScenario], feature_order: Sequence[str], limit: int
) -> list[CandidateScenario]:
    rank = {feature_id: position for position, feature_id in enumerate(feature_order)}
    ordered = sorted(
        candidates,
        key=lambda item: (
            not item.smoke,
            rank.get(item.feature_id, len(rank)),
            item.title,
            str(item.id),
        ),
    )
    return ordered[:limit]


async def accepted_scenarios(
    session: AsyncSession, target_id: uuid.UUID, feature_ids: Sequence[str]
) -> list[CandidateScenario]:
    if not feature_ids:
        return []
    rows = await session.execute(
        select(
            ScenarioRow.id,
            ScenarioRow.feature_id,
            ScenarioRow.origin,
            ScenarioRow.title,
            ScenarioRow.parsed["role"].astext,
            ScenarioRow.parsed["interface_id"].astext,
        ).where(
            ScenarioRow.target_id == target_id,
            ScenarioRow.status == ScenarioStatus.accepted,
            ScenarioRow.feature_id.in_(list(feature_ids)),
            or_(
                ScenarioRow.parsed["synthetic"].is_(None),
                ScenarioRow.parsed["synthetic"].as_boolean().is_(False),
            ),
        )
    )
    return [
        CandidateScenario(
            id=scenario_id,
            feature_id=feature_id,
            smoke=origin is ScenarioOrigin.bundle_example,
            title=title,
        )
        for scenario_id, feature_id, origin, title, role, interface_id in rows
        if feature_id is not None and role and interface_id
    ]


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def sum_up(mapping: PathMapping, found: int, chosen: int, truncated: bool) -> str:
    if not mapping.matched:
        return (
            "No feature claims any changed path, so no scenario is selected; run the smoke tier "
            "if the change is not only documentation or configuration"
        )
    text = (
        f"{plural(len(mapping.matched), 'feature')} touched, {plural(found, 'accepted scenario')} "
        f"found, {chosen} selected"
    )
    if truncated:
        text += f" (the limit cut {found - chosen} off)"
    if mapping.unmapped:
        text += f"; {plural(len(mapping.unmapped), 'changed path')} belong to no feature"
    return text


async def analyse_impact(
    session: AsyncSession, target_id: uuid.UUID, paths: Sequence[str], limit: int
) -> ImpactResult:
    target = await get_target(session, target_id)
    bundle = await latest_valid_bundle(session, target.id)
    changed = normalise_paths(paths)
    if bundle is None or bundle.manifest is None:
        return unscoped_result(target.id, None, [], NO_BUNDLE_REASON, limit)
    claims = feature_claims(bundle.manifest)
    all_features = manifest_feature_ids(bundle.manifest)
    if not claims:
        smoke = [
            item
            for item in await accepted_scenarios(session, target.id, all_features)
            if item.smoke
        ]
        return unscoped_result(target.id, bundle.id, smoke, NO_CODE_REASON, limit)
    mapping = map_paths(claims, changed)
    selected_ids = [claim.feature_id for claim in claims if claim.feature_id in mapping.matched]
    candidates = await accepted_scenarios(session, target.id, selected_ids)
    chosen = choose_scenarios(candidates, selected_ids, limit)
    counts = Counter(item.feature_id for item in candidates)
    truncated = len(candidates) > len(chosen)
    return ImpactResult(
        target_id=target.id,
        bundle_id=bundle.id,
        feature_ids=selected_ids,
        features=[
            ImpactFeature(feature_id=feature_id, matched_paths=mapping.matched[feature_id])
            for feature_id in selected_ids
        ],
        unmapped_paths=mapping.unmapped,
        scenario_ids=[item.id for item in chosen],
        scenario_count_by_feature={feature_id: counts[feature_id] for feature_id in selected_ids},
        total_scenarios=len(candidates),
        truncated=truncated,
        fallback="none",
        unscoped_reason=None,
        note=sum_up(mapping, len(candidates), len(chosen), truncated),
    )


def unscoped_result(
    target_id: uuid.UUID,
    bundle_id: uuid.UUID | None,
    smoke: Sequence[CandidateScenario],
    reason: str,
    limit: int,
) -> ImpactResult:
    feature_order = list(dict.fromkeys(item.feature_id for item in smoke))
    chosen = choose_scenarios(smoke, feature_order, limit)
    fallback: Literal["none", "smoke_tier"] = "smoke_tier" if bundle_id is not None else "none"
    note = (
        f"{reason}; the smoke tier of {plural(len(smoke), 'scenario')} is the fallback"
        if fallback == "smoke_tier"
        else reason
    )
    return ImpactResult(
        target_id=target_id,
        bundle_id=bundle_id,
        feature_ids=[],
        features=[],
        unmapped_paths=[],
        scenario_ids=[item.id for item in chosen],
        scenario_count_by_feature=dict(Counter(item.feature_id for item in smoke)),
        total_scenarios=len(smoke),
        truncated=len(smoke) > len(chosen),
        fallback=fallback,
        unscoped_reason=reason,
        note=note,
    )
