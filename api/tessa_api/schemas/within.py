from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, JsonValue, ValidationError, model_validator

from tessa_api.schemas.bundle import manifest_field, section_config
from tessa_api.schemas.bundle_references import ManifestProblem, to_validation_error

WITHIN_KEY = "within"
GOLD_TEMPLATE_MARKER = "${gold."
CASE_TEMPLATE_MARKER = "${case."
MAX_ADJUSTED_EXPONENT = 1000

WholeNumber = Annotated[int, Field(strict=True)]
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Distance = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


def within_field(
    title: str,
    description: str,
    examples: list[Any],
    order: int,
    widget: Literal["text", "number"] = "text",
    **options: Any,
) -> Any:
    return manifest_field(title, description, examples, "Expect", order, widget, **options)


def finite_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(repr(value))
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            return None
    else:
        return None
    if not number.is_finite() or abs(number.adjusted()) > MAX_ADJUSTED_EXPONENT:
        return None
    return number


class Within(BaseModel):
    model_config = section_config(
        "Tolerance",
        "A number that must lie within a distance of a target: an absolute distance, a relative "
        "distance, or both, in which case the larger limit applies.",
        "forbid",
    )

    of: WholeNumber | FiniteNumber | str = within_field(
        "Of",
        "The target: a number, a numeric string such as 12.50, or a ${gold.<key>} reference.",
        [12.5, "${gold.expected_total}"],
        1,
    )
    abs: Distance | None = within_field(
        "Absolute",
        "Largest accepted distance from the target, in the unit of the value.",
        [0.01],
        2,
        "number",
        default=None,
    )
    rel: Distance | None = within_field(
        "Relative",
        "Largest accepted distance as a fraction of the absolute value of the target; "
        "0.01 is one percent.",
        [0.01],
        3,
        "number",
        default=None,
    )

    @model_validator(mode="after")
    def states_a_limit_and_a_target(self) -> Self:
        problems: list[ManifestProblem] = []
        if self.abs is None and self.rel is None:
            problems.append(
                ManifestProblem(
                    code="within_limit_missing",
                    message="within needs abs, rel or both",
                    loc=(),
                )
            )
        if (
            isinstance(self.of, str)
            and GOLD_TEMPLATE_MARKER not in self.of
            and CASE_TEMPLATE_MARKER not in self.of
            and finite_decimal(self.of) is None
        ):
            problems.append(
                ManifestProblem(
                    code="within_target_invalid",
                    message=(
                        "of must be a number, a numeric string, a ${gold.<key>} "
                        "or a ${case.<column>} reference"
                    ),
                    loc=("of",),
                )
            )
        if problems:
            raise to_validation_error("Within", problems)
        return self


def is_tolerance_column(value: JsonValue) -> bool:
    return isinstance(value, dict) and WITHIN_KEY in value


def column_tolerance(value: JsonValue) -> Within | None:
    if isinstance(value, dict) and WITHIN_KEY in value:
        return Within.model_validate(value[WITHIN_KEY])
    return None


def describe_errors(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc'])}: {detail['msg']}"
        if detail["loc"]
        else str(detail["msg"])
        for detail in error.errors()
    )


def first_row_problems(first_row: Mapping[str, JsonValue]) -> list[ManifestProblem]:
    problems: list[ManifestProblem] = []
    for column, value in first_row.items():
        if not isinstance(value, dict) or WITHIN_KEY not in value:
            continue
        loc = ("first_row", column)
        if set(value) != {WITHIN_KEY}:
            problems.append(
                ManifestProblem(
                    code="db_within_shape",
                    message=f"Column {column!r}: within must be the only key of the mapping",
                    loc=loc,
                )
            )
            continue
        try:
            Within.model_validate(value[WITHIN_KEY])
        except ValidationError as error:
            problems.append(
                ManifestProblem(
                    code="db_within_invalid",
                    message=f"Column {column!r}: {describe_errors(error)}",
                    loc=loc,
                )
            )
    return problems


def listed_rows_problems(rows: list[dict[str, JsonValue]]) -> list[ManifestProblem]:
    return [
        ManifestProblem(
            code="db_within_rows",
            message=f"Column {column!r}: within is only supported in first_row",
            loc=("rows", position, column),
        )
        for position, row in enumerate(rows)
        for column, value in row.items()
        if is_tolerance_column(value)
    ]
