from typing import Any, Literal, Self

from pydantic import BaseModel, model_validator

from tessa_api.schemas.bundle import manifest_field as ui_field
from tessa_api.schemas.bundle import section_config
from tessa_api.schemas.bundle_files import ORACLE_NAME_PATTERN
from tessa_api.schemas.bundle_references import ManifestProblem, to_validation_error

DEFAULT_MAX_CASES = 500
MAX_CASES = 1000
MAX_CASE_STEPS = 5000
CASE_STEP_INDEX_STRIDE = 1000
MAX_CASE_FILE_BYTES = 2 * 1024 * 1024
CASE_COLUMN_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
CASE_FILE_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.csv$"
MAX_CASE_FILE_PATH_CHARS = 200


def cases_field(
    title: str,
    description: str,
    examples: list[Any],
    order: int,
    widget: Literal["text", "textarea", "select", "chips", "yaml", "number", "toggle"] = "text",
    **options: Any,
) -> Any:
    return ui_field(title, description, examples, "Cases", order, widget, **options)


class CaseSource(BaseModel):
    model_config = section_config(
        "Case source",
        "Where the cases come from: exactly one of seed_file and oracle. Each row is one case.",
        "forbid",
    )

    seed_file: str | None = cases_field(
        "Seed file",
        "Path of a CSV file inside the bundle; the first line names the columns.",
        ["seeds/cases.csv"],
        1,
        default=None,
        pattern=CASE_FILE_PATTERN,
        max_length=MAX_CASE_FILE_PATH_CHARS,
    )
    oracle: str | None = cases_field(
        "Oracle",
        "Name of an approved oracle of the bundle (oracle/<name>.yaml); each row it returns "
        "is one case.",
        ["labelled_cases"],
        2,
        default=None,
        pattern=ORACLE_NAME_PATTERN,
    )

    @model_validator(mode="after")
    def names_one_source(self) -> Self:
        problems: list[ManifestProblem] = []
        if (self.seed_file is None) == (self.oracle is None):
            problems.append(
                ManifestProblem(
                    code="case_source_ambiguous",
                    message="Give exactly one of seed_file and oracle",
                    loc=(),
                )
            )
        if self.seed_file is not None and ".." in self.seed_file.split("/"):
            problems.append(
                ManifestProblem(
                    code="case_file_invalid",
                    message="seed_file must stay inside the bundle: no .. segments",
                    loc=("seed_file",),
                    value=self.seed_file,
                )
            )
        if problems:
            raise to_validation_error("CaseSource", problems)
        return self


class CasesSpec(BaseModel):
    model_config = section_config(
        "Cases",
        "Runs the steps once for every row of a table of cases, with ${case.<column>} "
        "placeholders filled from the row. The scenario passes when the share of cases that "
        "pass is at least min_rate.",
        "forbid",
    )

    source: CaseSource = cases_field(
        "From",
        "Where the rows come from: {seed_file: <csv path>} or {oracle: <oracle name>}.",
        [{"seed_file": "seeds/cases.csv"}, {"oracle": "labelled_cases"}],
        1,
        "yaml",
        alias="from",
    )
    max: int = cases_field(
        "Maximum",
        "Most cases that run; later rows are left out.",
        [500],
        2,
        "number",
        default=DEFAULT_MAX_CASES,
        ge=1,
        le=MAX_CASES,
    )
    min_rate: float = cases_field(
        "Minimum rate",
        "Smallest share of cases that must pass, from 0 to 1.",
        [0.95],
        3,
        "number",
        ge=0,
        le=1,
    )
