import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.db.models import BundleRow, QuestionRow
from tessa_api.db.models import Target as TargetRow
from tessa_api.db.models import User as UserRow
from tessa_api.errors import ApiError, not_found
from tessa_api.ids import new_id
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.enums import QuestionStatus
from tessa_api.schemas.questions import (
    Question,
    QuestionAnswer,
    QuestionAnswerCreate,
    QuestionCreate,
    QuestionPage,
)
from tessa_api.services.pagination import PageQuery, SortableColumn, paginate, sortable
from tessa_api.services.question_answers import (
    latest_valid_manifest,
    manifest_feature_ids,
    user_names,
)
from tessa_api.services.targets import get_active_target, get_target

ROUNDS_PER_BUNDLE_VERSION = 3
UNKNOWN_NAME = "Unknown"

QUESTION_SORT_COLUMNS: dict[str, SortableColumn] = {
    "created_at": sortable(QuestionRow.created_at, datetime),
}
QUESTION_ID_COLUMN = sortable(QuestionRow.id, uuid.UUID)


def related_user_ids(rows: Sequence[QuestionRow]) -> set[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    for row in rows:
        if row.asked_by is not None:
            ids.add(row.asked_by)
        if row.answered_by is not None:
            ids.add(row.answered_by)
    return ids


def to_answer(row: QuestionRow, names: Mapping[uuid.UUID, str]) -> QuestionAnswer | None:
    if row.status is not QuestionStatus.answered:
        return None
    if row.answered_by is None or row.answered_at is None:
        return None
    return QuestionAnswer(
        choice=row.answer_choice,
        text=row.answer_text,
        answered_by=row.answered_by,
        answered_by_name=names.get(row.answered_by, UNKNOWN_NAME),
        answered_at=row.answered_at,
    )


def to_question(row: QuestionRow, names: Mapping[uuid.UUID, str]) -> Question:
    return Question(
        id=row.id,
        target_id=row.target_id,
        bundle_id=row.bundle_id,
        bundle_version=row.bundle_version,
        feature_id=row.feature_id,
        text=row.text,
        options=list(row.options),
        allow_free_answer=row.allow_free_answer,
        status=row.status,
        round=row.round,
        asked_by=row.asked_by,
        asked_by_name=names.get(row.asked_by) if row.asked_by is not None else None,
        created_at=row.created_at,
        answer=to_answer(row, names),
    )


async def question_view(session: AsyncSession, row: QuestionRow) -> Question:
    return to_question(row, await user_names(session, related_user_ids([row])))


async def list_questions(
    session: AsyncSession,
    target_id: uuid.UUID,
    query: PageQuery,
    statuses: Sequence[QuestionStatus] | None,
    feature_id: str | None,
) -> QuestionPage:
    await get_target(session, target_id)
    statement = select(QuestionRow).where(QuestionRow.target_id == target_id)
    if statuses:
        statement = statement.where(QuestionRow.status.in_(list(statuses)))
    if feature_id:
        statement = statement.where(QuestionRow.feature_id == feature_id)
    page = await paginate(session, statement, QUESTION_SORT_COLUMNS, QUESTION_ID_COLUMN, query)
    rows: list[QuestionRow] = [row[0] for row in page.rows]
    names = await user_names(session, related_user_ids(rows))
    return QuestionPage(
        items=[to_question(row, names) for row in rows],
        next_cursor=page.next_cursor,
        total=page.total,
    )


def unknown_feature(feature_id: str) -> ApiError:
    detail = ErrorDetail(
        loc=["body", "feature_id"],
        code="unknown_feature",
        message=f"Feature {feature_id!r} is not in the latest valid bundle of the target",
    )
    return ApiError(422, "unknown_feature", "The feature is not in the bundle", [detail])


def already_open() -> ApiError:
    return ApiError(
        409,
        "question_already_open",
        "An open question about this feature with the same text exists",
    )


def rounds_exhausted() -> ApiError:
    return ApiError(
        409,
        "question_rounds_exhausted",
        f"This bundle version already had {ROUNDS_PER_BUNDLE_VERSION} rounds of questions; "
        "upload a new bundle version to ask more",
    )


def not_open(row: QuestionRow) -> ApiError:
    return ApiError(409, "question_not_open", f"The question is already {row.status.value}")


def answer_invalid(field: str, code: str, message: str) -> ApiError:
    detail = ErrorDetail(loc=["body", field], code=code, message=message)
    return ApiError(422, "validation_failed", "Request validation failed", [detail])


async def latest_bundle_ref(
    session: AsyncSession, target_id: uuid.UUID
) -> tuple[uuid.UUID, int] | None:
    row = (
        await session.execute(
            select(BundleRow.id, BundleRow.version)
            .where(BundleRow.target_id == target_id)
            .order_by(BundleRow.version.desc())
            .limit(1)
        )
    ).first()
    return None if row is None else (row[0], row[1])


def same_bundle_version(version: int | None) -> ColumnElement[bool]:
    if version is None:
        return QuestionRow.bundle_version.is_(None)
    return QuestionRow.bundle_version == version


async def has_open_twin(
    session: AsyncSession, target_id: uuid.UUID, feature_id: str, text: str
) -> bool:
    found = await session.scalar(
        select(QuestionRow.id)
        .where(
            QuestionRow.target_id == target_id,
            QuestionRow.status == QuestionStatus.open,
            QuestionRow.feature_id == feature_id,
            QuestionRow.text == text,
        )
        .limit(1)
    )
    return found is not None


async def round_for_new_question(
    session: AsyncSession, target_id: uuid.UUID, bundle_version: int | None
) -> int:
    scope = (QuestionRow.target_id == target_id, same_bundle_version(bundle_version))
    current = await session.scalar(select(func.max(QuestionRow.round)).where(*scope))
    if current is None:
        return 1
    still_open = await session.scalar(
        select(func.count())
        .select_from(QuestionRow)
        .where(*scope, QuestionRow.round == current, QuestionRow.status == QuestionStatus.open)
    )
    if still_open:
        return int(current)
    if current >= ROUNDS_PER_BUNDLE_VERSION:
        raise rounds_exhausted()
    return int(current) + 1


async def create_question(
    session: AsyncSession, user: UserRow, target_id: uuid.UUID, body: QuestionCreate
) -> Question:
    target = await get_active_target(session, target_id)
    await session.execute(select(TargetRow.id).where(TargetRow.id == target.id).with_for_update())
    feature_id = body.feature_id.strip()
    text = body.text.strip()
    has_manifest, manifest = await latest_valid_manifest(session, target.id)
    if has_manifest and feature_id not in manifest_feature_ids(manifest):
        raise unknown_feature(feature_id)
    if await has_open_twin(session, target.id, feature_id, text):
        raise already_open()
    bundle_id: uuid.UUID | None = None
    bundle_version: int | None = None
    latest = await latest_bundle_ref(session, target.id)
    if latest is not None:
        bundle_id, bundle_version = latest
    row = QuestionRow(
        id=new_id(),
        target_id=target.id,
        bundle_id=bundle_id,
        bundle_version=bundle_version,
        feature_id=feature_id,
        text=text,
        options=list(body.options),
        allow_free_answer=body.allow_free_answer,
        status=QuestionStatus.open,
        round=await round_for_new_question(session, target.id, bundle_version),
        asked_by=user.id,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    view = to_question(row, {user.id: user.name})
    await session.commit()
    return view


async def open_question_for_update(session: AsyncSession, question_id: uuid.UUID) -> QuestionRow:
    row = await session.get(QuestionRow, question_id, with_for_update=True)
    if row is None:
        raise not_found("Question not found")
    if row.status is not QuestionStatus.open:
        raise not_open(row)
    return row


def checked_answer(row: QuestionRow, body: QuestionAnswerCreate) -> tuple[str | None, str | None]:
    choice = body.choice.strip() if body.choice is not None else None
    text = body.text.strip() if body.text is not None else None
    choice = choice or None
    text = text or None
    if choice is None and text is None:
        raise answer_invalid("choice", "answer_required", "Send a choice, a text or both")
    if choice is not None and choice not in row.options:
        raise answer_invalid("choice", "unknown_choice", "The choice is not one of the options")
    if text is not None and not row.allow_free_answer:
        raise answer_invalid("text", "free_answer_not_allowed", "The question takes no free text")
    return choice, text


async def answer_question(
    session: AsyncSession, user: UserRow, question_id: uuid.UUID, body: QuestionAnswerCreate
) -> Question:
    row = await open_question_for_update(session, question_id)
    row.answer_choice, row.answer_text = checked_answer(row, body)
    row.status = QuestionStatus.answered
    row.answered_by = user.id
    row.answered_at = datetime.now(UTC)
    await session.flush()
    names = await user_names(session, related_user_ids([row]))
    view = to_question(row, {**names, user.id: user.name})
    await session.commit()
    return view


async def withdraw_question(session: AsyncSession, question_id: uuid.UUID) -> Question:
    row = await open_question_for_update(session, question_id)
    row.status = QuestionStatus.withdrawn
    await session.flush()
    view = await question_view(session, row)
    await session.commit()
    return view
