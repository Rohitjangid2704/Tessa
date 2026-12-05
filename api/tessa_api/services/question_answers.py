import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import BundleRow, QuestionRow, User
from tessa_api.schemas.enums import BundleValidationStatus, CriterionOriginKind, QuestionStatus

ANSWERS_BLOCK_MAX_CHARS = 6000
ITEM_SEPARATOR = "\n\n"
UNKNOWN_REVIEWER = "a reviewer who is no longer known"


def mappings_of(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def manifest_feature_ids(manifest: Mapping[str, Any] | None) -> frozenset[str]:
    if manifest is None:
        return frozenset()
    return frozenset(
        str(feature["id"]) for feature in mappings_of(manifest.get("features")) if "id" in feature
    )


def answer_criterion_refs(manifest: Mapping[str, Any] | None) -> frozenset[str]:
    if manifest is None:
        return frozenset()
    refs: set[str] = set()
    for feature in mappings_of(manifest.get("features")):
        for criterion in mappings_of(feature.get("criteria")):
            origin = criterion.get("origin")
            if not isinstance(origin, Mapping):
                continue
            if origin.get("kind") == CriterionOriginKind.answer.value and origin.get("ref"):
                refs.add(str(origin["ref"]))
    return frozenset(refs)


async def latest_bundle_version(session: AsyncSession, target_id: uuid.UUID) -> int | None:
    return await session.scalar(
        select(BundleRow.version)
        .where(BundleRow.target_id == target_id)
        .order_by(BundleRow.version.desc())
        .limit(1)
    )


async def latest_valid_manifest(
    session: AsyncSession, target_id: uuid.UUID
) -> tuple[bool, Mapping[str, Any] | None]:
    row = (
        await session.execute(
            select(BundleRow.manifest)
            .where(
                BundleRow.target_id == target_id,
                BundleRow.validation_status == BundleValidationStatus.valid,
            )
            .order_by(BundleRow.version.desc())
            .limit(1)
        )
    ).first()
    if row is None or row[0] is None:
        return False, None
    return True, row[0]


def is_still_wanted(
    row: QuestionRow,
    latest_version: int | None,
    has_manifest: bool,
    feature_ids: frozenset[str],
    converted: frozenset[str],
) -> bool:
    if row.bundle_version == latest_version:
        return True
    if has_manifest and row.feature_id not in feature_ids:
        return False
    return str(row.id) not in converted


def order_key(row: QuestionRow) -> tuple[int, int, float]:
    answered_at = row.answered_at.timestamp() if row.answered_at is not None else 0.0
    return (row.bundle_version or 0, row.round, answered_at)


def answer_words(row: QuestionRow) -> str:
    choice = (row.answer_choice or "").strip()
    text = (row.answer_text or "").strip()
    if choice and text:
        return f"{choice} - {text}"
    return choice or text


def format_item(row: QuestionRow, reviewer_name: str) -> str:
    day = row.answered_at.date().isoformat() if row.answered_at is not None else "an unknown day"
    return (
        f"Question {row.id}: {row.text} (feature {row.feature_id})\n"
        f"Answer by {reviewer_name} on {day}: {answer_words(row)}"
    )


def newest_that_fit(items: Sequence[str]) -> list[str]:
    kept: list[str] = []
    used = 0
    for item in reversed(items):
        cost = len(item) + (len(ITEM_SEPARATOR) if kept else 0)
        if used + cost > ANSWERS_BLOCK_MAX_CHARS:
            break
        kept.append(item)
        used += cost
    kept.reverse()
    return kept


async def user_names(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    users = await session.scalars(select(User).where(User.id.in_(list(user_ids))))
    return {user.id: user.name for user in users}


def reviewer_name(row: QuestionRow, names: Mapping[uuid.UUID, str]) -> str:
    if row.answered_by is None:
        return UNKNOWN_REVIEWER
    return names.get(row.answered_by, UNKNOWN_REVIEWER)


async def answers_block(session: AsyncSession, target_id: uuid.UUID) -> str:
    answered = list(
        await session.scalars(
            select(QuestionRow).where(
                QuestionRow.target_id == target_id, QuestionRow.status == QuestionStatus.answered
            )
        )
    )
    if not answered:
        return ""
    latest_version = await latest_bundle_version(session, target_id)
    has_manifest, manifest = await latest_valid_manifest(session, target_id)
    feature_ids = manifest_feature_ids(manifest)
    converted = answer_criterion_refs(manifest)
    wanted = [
        row
        for row in answered
        if is_still_wanted(row, latest_version, has_manifest, feature_ids, converted)
    ]
    if not wanted:
        return ""
    names = await user_names(
        session, {row.answered_by for row in wanted if row.answered_by is not None}
    )
    items = [format_item(row, reviewer_name(row, names)) for row in sorted(wanted, key=order_key)]
    return ITEM_SEPARATOR.join(newest_that_fit(items))
