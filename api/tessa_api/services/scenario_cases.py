import csv
import io
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue, ValidationError

from tessa_api.schemas.bundle_references import walk_strings
from tessa_api.schemas.cases import CASE_COLUMN_PATTERN
from tessa_api.schemas.measure import CASE_TEXT_MAX_CHARS
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.services.gold_interpolation import text_of_value

CASE_REFERENCE_PATTERN = re.compile(r"\$\{case\.([A-Za-z_][A-Za-z0-9_]*)\}")
LOOSE_CASE_REFERENCE_PATTERN = re.compile(r"\$\{case\.[^}]*\}")
CASE_COLUMN_REGEX = re.compile(CASE_COLUMN_PATTERN)
PLACEHOLDER_OPENER = "${"
CASES_KEY = "cases"
MAX_SHOWN_COLUMNS = 30

NO_CASES = "no_cases"
CASES_PASSED = "cases_passed"
CASES_BELOW_THRESHOLD = "cases_below_threshold"
CASES_UNAVAILABLE = "cases_unavailable"
CASES_TOO_LARGE = "cases_too_large"

Location = tuple[str | int, ...]


class CaseSubstitutionError(ValueError):
    """A case cannot fill the placeholders of the scenario."""


class CaseTableError(ValueError):
    """A table of cases is not readable."""


@dataclass(frozen=True, slots=True)
class CaseTable:
    columns: tuple[str, ...]
    rows: tuple[dict[str, str], ...]
    total_rows: int


def case_references(node: Any, loc: Location) -> Iterator[tuple[Location, str]]:
    for where, text in walk_strings(node, loc):
        for match in CASE_REFERENCE_PATTERN.finditer(text):
            yield where, match.group(1)


def malformed_case_references(text: str) -> list[str]:
    return [
        match.group(0)
        for match in LOOSE_CASE_REFERENCE_PATTERN.finditer(text)
        if CASE_REFERENCE_PATTERN.fullmatch(match.group(0)) is None
    ]


def substitute_text(text: str, row: Mapping[str, str]) -> str:
    def fill(match: re.Match[str]) -> str:
        column = match.group(1)
        value = row.get(column)
        if value is None:
            raise CaseSubstitutionError(f"the case has no column {column!r}")
        if PLACEHOLDER_OPENER in value:
            raise CaseSubstitutionError(
                f"column {column!r} holds a value with '{PLACEHOLDER_OPENER}', which a case "
                "value may not contain"
            )
        return value

    return CASE_REFERENCE_PATTERN.sub(fill, text)


def substitute_value(value: JsonValue, row: Mapping[str, str]) -> JsonValue:
    if isinstance(value, str):
        return substitute_text(value, row)
    if isinstance(value, list):
        return [substitute_value(item, row) for item in value]
    if isinstance(value, dict):
        return {key: substitute_value(item, row) for key, item in value.items()}
    return value


def substitute_case(doc: ScenarioDoc, row: Mapping[str, str]) -> ScenarioDoc:
    document = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    document.pop(CASES_KEY, None)
    substituted = substitute_value(document, row)
    try:
        return ScenarioDoc.model_validate(substituted)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "the document"
        raise CaseSubstitutionError(
            f"the scenario is not valid with this case, at {where}: {first['msg']}"
        ) from None


def case_columns_problem(columns: tuple[str, ...]) -> str | None:
    seen: set[str] = set()
    for position, name in enumerate(columns, start=1):
        if CASE_COLUMN_REGEX.fullmatch(name) is None:
            return (
                f"column {position} ({name!r}) is not a usable name; use letters, digits and "
                "underscores, not starting with a digit"
            )
        if name in seen:
            return f"the column {name!r} appears twice in the first line"
        seen.add(name)
    return None


def parse_case_table(text: str, limit: int) -> CaseTable:
    reader = csv.reader(io.StringIO(text.removeprefix("﻿"), newline=""))
    try:
        header = next(reader, None)
        if header is None:
            raise CaseTableError("the file is empty; its first line must name the columns")
        columns = tuple(name.strip() for name in header)
        problem = case_columns_problem(columns)
        if problem is not None:
            raise CaseTableError(problem)
        rows: list[dict[str, str]] = []
        total = 0
        for fields in reader:
            if not any(field.strip() for field in fields):
                continue
            if len(fields) != len(columns):
                raise CaseTableError(
                    f"line {reader.line_num} has {len(fields)} values but the first line "
                    f"names {len(columns)} columns"
                )
            total += 1
            if len(rows) < limit:
                rows.append(dict(zip(columns, fields, strict=True)))
    except csv.Error as error:
        raise CaseTableError(f"the file is not valid CSV: {error}") from None
    return CaseTable(columns=columns, rows=tuple(rows), total_rows=total)


def case_row_of(row: Mapping[str, JsonValue]) -> dict[str, str]:
    return {str(key): text_of_value(value) for key, value in row.items()}


def shown_case(row: Mapping[str, str]) -> dict[str, str]:
    return {
        key[:CASE_TEXT_MAX_CHARS]: value[:CASE_TEXT_MAX_CHARS]
        for key, value in list(row.items())[:MAX_SHOWN_COLUMNS]
    }
