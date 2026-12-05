from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from tessa_api.deps import MemberUser, SessionDep, ViewerUser
from tessa_api.errors import error_responses
from tessa_api.schemas.enums import QuestionStatus
from tessa_api.schemas.questions import (
    Question,
    QuestionAnswerCreate,
    QuestionCreate,
    QuestionPage,
)
from tessa_api.services import questions as question_service
from tessa_api.services.pagination import PageQuery, UnknownQueryRejected, page_query

router = APIRouter(tags=["questions"])

QUESTION_SORT_KEYS = ("created_at",)
QuestionPageQuery = Annotated[PageQuery, Depends(page_query(QUESTION_SORT_KEYS, "-created_at"))]


@router.get(
    "/targets/{target_id}/questions",
    response_model=QuestionPage,
    summary="Questions asked about a target, newest first",
    responses=error_responses(401, 403, 404, 422),
)
async def list_questions(
    target_id: UUID,
    user: ViewerUser,
    session: SessionDep,
    page: QuestionPageQuery,
    status: Annotated[list[QuestionStatus] | None, Query()] = None,
    feature_id: Annotated[str | None, Query(max_length=200)] = None,
) -> QuestionPage:
    return await question_service.list_questions(session, target_id, page, status, feature_id)


@router.post(
    "/targets/{target_id}/questions",
    status_code=201,
    response_model=Question,
    summary="Ask a question about a feature; at most three rounds per bundle version",
    responses=error_responses(401, 403, 404, 409, 422),
)
async def create_question(
    target_id: UUID, body: QuestionCreate, user: MemberUser, session: SessionDep
) -> Question:
    return await question_service.create_question(session, user, target_id, body)


@router.put(
    "/questions/{question_id}/answer",
    response_model=Question,
    summary="Answer an open question; only members and admins may answer",
    responses=error_responses(401, 403, 404, 409, 422),
    dependencies=[UnknownQueryRejected],
)
async def answer_question(
    question_id: UUID, body: QuestionAnswerCreate, user: MemberUser, session: SessionDep
) -> Question:
    return await question_service.answer_question(session, user, question_id, body)


@router.post(
    "/questions/{question_id}/withdraw",
    response_model=Question,
    summary="Withdraw an open question",
    responses=error_responses(401, 403, 404, 409),
    dependencies=[UnknownQueryRejected],
)
async def withdraw_question(question_id: UUID, user: MemberUser, session: SessionDep) -> Question:
    return await question_service.withdraw_question(session, question_id)
