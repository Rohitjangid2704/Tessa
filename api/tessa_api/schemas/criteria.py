from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.config import JsonDict

from tessa_api.schemas.bundle_references import ManifestProblem, to_validation_error
from tessa_api.schemas.enums import CriterionOriginKind

CRITERION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
MAX_STATEMENT_CHARS = 500
MAX_CRITERIA_PER_FEATURE = 100
MAX_REFERENCE_CHARS = 300
CRITERIA_GROUP = "Criteria"

CriteriaWidget = Literal["text", "textarea", "select", "yaml"]


def criteria_config(title: str, description: str) -> ConfigDict:
    return ConfigDict(
        extra="allow",
        title=title,
        json_schema_extra={"description": description},
        populate_by_name=True,
        serialize_by_alias=True,
        str_strip_whitespace=True,
    )


def criteria_field(
    title: str,
    description: str,
    examples: list[Any],
    order: int,
    widget: CriteriaWidget = "text",
    **options: Any,
) -> Any:
    ui_hints: JsonDict = {
        "label": title,
        "group": CRITERIA_GROUP,
        "order": order,
        "widget": widget,
    }
    return Field(
        title=title,
        description=description,
        examples=examples,
        json_schema_extra={"x-ui": ui_hints},
        **options,
    )


class CriterionOrigin(BaseModel):
    model_config = criteria_config(
        "Criterion origin",
        "Where an acceptance criterion comes from: a requirement document, a user story, a "
        "ticket, or the answer of a person to a question Tessa asked.",
    )

    kind: CriterionOriginKind = criteria_field(
        "Kind", "What sort of source states the criterion.", ["requirement"], 1, "select"
    )
    ref: str | None = criteria_field(
        "Reference",
        "Path or id of the requirement document, id of the story or ticket, or id of the "
        "question for an answer.",
        ["docs/requirements/rooms.md#r-12", "PROJ-481"],
        2,
        default=None,
        min_length=1,
        max_length=MAX_REFERENCE_CHARS,
    )
    by: str | None = criteria_field(
        "By",
        "The person who gave the answer; required when kind is answer.",
        ["A. Reviewer"],
        3,
        default=None,
        min_length=1,
        max_length=MAX_REFERENCE_CHARS,
    )

    @model_validator(mode="after")
    def answers_name_their_person(self) -> Self:
        if self.kind is CriterionOriginKind.answer and self.by is None:
            raise to_validation_error(
                "CriterionOrigin",
                [
                    ManifestProblem(
                        code="criterion_missing_person",
                        message="A criterion that comes from an answer must name the person "
                        "who gave it in by",
                        loc=("by",),
                    )
                ],
            )
        return self


class AcceptanceCriterion(BaseModel):
    model_config = criteria_config(
        "Acceptance criterion",
        "One statement of what a feature must do, with a stable id and the source that states "
        "it. A scenario proves a criterion by citing its id.",
    )

    id: str = criteria_field(
        "Id",
        "Stable id, unique in the whole manifest; scenarios cite it in proves.",
        ["AC-12", "rooms.list.empty"],
        1,
        pattern=CRITERION_ID_PATTERN,
    )
    statement: str = criteria_field(
        "Statement",
        "What must hold, in one or two plain sentences.",
        ["A manager sees only the rooms of their own property."],
        2,
        "textarea",
        min_length=1,
        max_length=MAX_STATEMENT_CHARS,
    )
    origin: CriterionOrigin = criteria_field(
        "Origin",
        "The source that states the criterion.",
        [{"kind": "requirement", "ref": "docs/requirements/rooms.md#r-12"}],
        3,
        "yaml",
    )
