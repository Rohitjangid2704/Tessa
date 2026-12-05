from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from tessa_api.schemas.common import Timestamp
from tessa_api.schemas.enums import QuestionStatus

QUESTION_FEATURE_MAX_LENGTH = 200
QUESTION_TEXT_MAX_LENGTH = 1000
QUESTION_OPTION_MAX_LENGTH = 200
QUESTION_MIN_OPTIONS = 2
QUESTION_MAX_OPTIONS = 4
QUESTION_ANSWER_MAX_LENGTH = 2000

QuestionOption = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=QUESTION_OPTION_MAX_LENGTH),
]


class QuestionAnswer(BaseModel):
    choice: str | None = Field(description="the option the reviewer picked, if any")
    text: str | None = Field(description="the free answer of the reviewer, if any")
    answered_by: UUID = Field(description="reviewer who answered")
    answered_by_name: str = Field(description="name of that reviewer")
    answered_at: Timestamp = Field(description="when the question was answered")


class Question(BaseModel):
    id: UUID
    target_id: UUID
    bundle_id: UUID | None = Field(description="bundle that was the latest when it was asked")
    bundle_version: int | None = Field(
        description="version of that bundle; rounds are counted per bundle version"
    )
    feature_id: str = Field(description="feature of the bundle the question is about")
    text: str
    options: list[str] = Field(description="two to four answers to choose from")
    allow_free_answer: bool = Field(description="whether the reviewer may also write an answer")
    status: QuestionStatus
    round: int = Field(ge=1, description="round of the bundle version, from 1 to 3")
    asked_by: UUID | None
    asked_by_name: str | None
    created_at: Timestamp
    answer: QuestionAnswer | None = Field(description="set exactly when status is answered")


class QuestionCreate(BaseModel):
    feature_id: str = Field(min_length=1, max_length=QUESTION_FEATURE_MAX_LENGTH)
    text: str = Field(min_length=1, max_length=QUESTION_TEXT_MAX_LENGTH)
    options: list[QuestionOption] = Field(
        min_length=QUESTION_MIN_OPTIONS, max_length=QUESTION_MAX_OPTIONS
    )
    allow_free_answer: bool = True

    @field_validator("feature_id", "text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("options")
    @classmethod
    def options_are_unique(cls, value: list[str]) -> list[str]:
        if len({option.casefold() for option in value}) != len(value):
            raise ValueError("options must be different from each other")
        return value


class QuestionAnswerCreate(BaseModel):
    choice: str | None = Field(
        default=None,
        max_length=QUESTION_OPTION_MAX_LENGTH,
        description="one of the options of the question",
    )
    text: str | None = Field(
        default=None,
        max_length=QUESTION_ANSWER_MAX_LENGTH,
        description="a free answer; only when the question allows it",
    )

    @model_validator(mode="after")
    def carries_an_answer(self) -> Self:
        has_text = self.text is not None and bool(self.text.strip())
        if self.choice is None and not has_text:
            raise ValueError("send a choice, a text or both")
        return self


class QuestionPage(BaseModel):
    items: list[Question]
    next_cursor: str | None
    total: int | None
