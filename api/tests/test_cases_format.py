from collections.abc import Mapping
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import OracleApproval, VerdictStatus, VerdictTier
from tessa_api.schemas.measure import CASE_TEXT_MAX_CHARS, CaseFailure, CaseMeasure
from tessa_api.schemas.scenario import HttpStep, ScenarioDoc
from tessa_api.services.bundle_validator import BundleAnalysis, validate_bundle
from tessa_api.services.manifest_loader import load_manifest
from tessa_api.services.scenario_cases import (
    CaseSubstitutionError,
    CaseTableError,
    case_references,
    case_row_of,
    malformed_case_references,
    parse_case_table,
    shown_case,
    substitute_case,
)
from tessa_api.services.scenario_truth_checks import OracleView
from tessa_api.services.scenario_validator import (
    ScenarioBundleView,
    ScenarioCheck,
    build_scenario_view,
    validate_scenario_text,
)
from tessa_api.services.verdict_rollup import aggregate_attempt_verdicts, refreshed_attempt_verdict
from tests.bundle_fixtures import DEFAULT_TARGET_TOKEN, Files, gracie_like

FEATURE = "smart_log.read.open_maintenance"
SCENARIO_PATH = f"scenarios/{FEATURE}/classify.yaml"
MANIFEST_LIMIT = 1024 * 1024
ROW = {"id": "17", "text": "broken lamp", "label": "repair"}


def step(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "adapter": "http",
        "request": {
            "method": "GET",
            "path": "/tickets/${case.id}",
            "query": {"q": "${case.text}"},
        },
        "expect": {"status": 200, "fields": [{"path": "label", "equals": "${case.label}"}]},
    }
    return {**base, **overrides}


def scenario(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": 1,
        "title": "Classify the tickets",
        "family": "smart-log",
        "role": "staff",
        "interface_id": "chat_sse",
        "from_code": True,
        "cases": {"from": {"seed_file": "seeds/cases.csv"}, "min_rate": 0.9},
        "steps": [step()],
    }
    return {**base, **overrides}


def failures(caught: pytest.ExceptionInfo[ValidationError]) -> list[tuple[str, tuple[Any, ...]]]:
    return [(error["type"], tuple(error["loc"])) for error in caught.value.errors()]


def http_step(document: ScenarioDoc) -> HttpStep:
    first = document.steps[0]
    assert isinstance(first, HttpStep)
    return first


def test_a_scenario_with_cases_parses_and_keeps_the_from_key() -> None:
    parsed = ScenarioDoc.model_validate(scenario())
    assert parsed.cases is not None
    assert parsed.cases.source.seed_file == "seeds/cases.csv"
    assert parsed.cases.source.oracle is None
    assert parsed.cases.max == 500
    assert parsed.cases.min_rate == 0.9
    dumped = parsed.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert dumped["cases"] == {
        "from": {"seed_file": "seeds/cases.csv"},
        "max": 500,
        "min_rate": 0.9,
    }
    assert ScenarioDoc.model_validate(dumped) == parsed


def test_the_cases_come_from_an_oracle_too() -> None:
    document = scenario(cases={"from": {"oracle": "labelled_cases"}, "max": 20, "min_rate": 1})
    parsed = ScenarioDoc.model_validate(document)
    assert parsed.cases is not None
    assert parsed.cases.source.oracle == "labelled_cases"
    assert parsed.cases.max == 20


def test_a_scenario_without_cases_has_none() -> None:
    document = scenario()
    del document["cases"]
    assert ScenarioDoc.model_validate(document).cases is None


@pytest.mark.parametrize("source", [{}, {"seed_file": "seeds/a.csv", "oracle": "labelled"}])
def test_the_source_names_exactly_one_of_file_and_oracle(source: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases={"from": source, "min_rate": 0.5}))
    assert [code for code, _ in failures(caught)] == ["case_source_ambiguous"]


def test_the_from_key_and_the_threshold_are_required() -> None:
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases={"min_rate": 0.5}))
    assert failures(caught) == [("missing", ("cases", "from"))]
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases={"from": {"oracle": "labelled"}}))
    assert failures(caught) == [("missing", ("cases", "min_rate"))]


@pytest.mark.parametrize(
    ("key", "value", "code"),
    [
        ("max", 0, "greater_than_equal"),
        ("max", 1001, "less_than_equal"),
        ("min_rate", -0.1, "greater_than_equal"),
        ("min_rate", 1.1, "less_than_equal"),
    ],
)
def test_max_and_min_rate_stay_inside_their_limits(key: str, value: float, code: str) -> None:
    cases = {"from": {"oracle": "labelled"}, "min_rate": 0.5, key: value}
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases=cases))
    assert failures(caught) == [(code, ("cases", key))]


def test_a_boundary_value_is_accepted() -> None:
    cases = {"from": {"oracle": "labelled"}, "min_rate": 1, "max": 1000}
    assert ScenarioDoc.model_validate(scenario(cases=cases)).cases is not None


def test_an_unknown_key_in_cases_is_refused() -> None:
    cases = {"from": {"oracle": "labelled"}, "min_rate": 0.5, "min": 1}
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases=cases))
    assert failures(caught) == [("extra_forbidden", ("cases", "min"))]


@pytest.mark.parametrize(
    "path", ["seeds/cases.txt", "/seeds/cases.csv", "../cases.csv", "seeds/ cases.csv"]
)
def test_the_seed_file_is_a_csv_path_inside_the_bundle(path: str) -> None:
    cases = {"from": {"seed_file": path}, "min_rate": 0.5}
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases=cases))
    assert failures(caught) == [("string_pattern_mismatch", ("cases", "from", "seed_file"))]


def test_a_seed_file_may_not_climb_out_of_the_bundle() -> None:
    cases = {"from": {"seed_file": "seeds/../cases.csv"}, "min_rate": 0.5}
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases=cases))
    assert [code for code, _ in failures(caught)] == ["case_file_invalid"]


def test_steps_of_a_scenario_with_cases_cannot_use_expect_db() -> None:
    checked = step(expect_db={"oracle": "issue_by_title", "expect": {"row_count": 1}})
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(steps=[step(), checked]))
    assert failures(caught) == [("cases_expect_db_unsupported", ("steps", 1, "expect_db"))]


def test_the_steps_of_all_cases_together_are_capped() -> None:
    cases = {"from": {"oracle": "labelled"}, "max": 1000, "min_rate": 0.5}
    with pytest.raises(ValidationError) as caught:
        ScenarioDoc.model_validate(scenario(cases=cases, steps=[step() for _ in range(6)]))
    assert failures(caught) == [("cases_too_many_steps", ("cases", "max"))]
    fits = ScenarioDoc.model_validate(scenario(cases=cases, steps=[step() for _ in range(5)]))
    assert fits.cases is not None


def test_substitution_fills_every_string_and_leaves_the_original_alone() -> None:
    original = ScenarioDoc.model_validate(scenario())
    filled = substitute_case(original, ROW)
    assert filled.cases is None
    first = http_step(filled)
    assert first.request.path == "/tickets/17"
    assert first.request.query == {"q": "broken lamp"}
    assert first.expect.fields[0].equals == "repair"
    assert original.cases is not None
    assert http_step(original).request.path == "/tickets/${case.id}"


def test_substitution_reaches_bodies_and_mixed_text() -> None:
    body = {"note": ["${case.id}-${case.label}"], "nested": {"text": "${case.text}!"}}
    document = scenario(
        steps=[step(request={"method": "POST", "path": "/notes", "body": body})],
    )
    filled = substitute_case(ScenarioDoc.model_validate(document), ROW)
    assert http_step(filled).request.body == {
        "note": ["17-repair"],
        "nested": {"text": "broken lamp!"},
    }


def test_a_column_the_case_lacks_is_an_error() -> None:
    document = ScenarioDoc.model_validate(scenario())
    with pytest.raises(CaseSubstitutionError, match="no column 'label'"):
        substitute_case(document, {"id": "1", "text": "a"})


def test_a_value_that_looks_like_a_placeholder_is_refused() -> None:
    document = ScenarioDoc.model_validate(scenario())
    with pytest.raises(CaseSubstitutionError, match="may not contain"):
        substitute_case(document, {**ROW, "text": "${API_TOKEN}"})


def test_a_value_that_breaks_the_scenario_is_an_error() -> None:
    document = ScenarioDoc.model_validate(scenario())
    with pytest.raises(CaseSubstitutionError, match="not valid with this case"):
        substitute_case(document, {**ROW, "id": "a b"})


def test_references_are_found_with_their_location() -> None:
    found = list(case_references({"steps": [{"path": "/a/${case.id}/${case.label}"}]}, ()))
    assert found == [
        (("steps", 0, "path"), "id"),
        (("steps", 0, "path"), "label"),
    ]
    assert malformed_case_references("${case.} ${case.1x} ${case.ok}") == ["${case.}", "${case.1x}"]


def test_a_csv_table_has_a_header_and_skips_blank_lines() -> None:
    table = parse_case_table('﻿id,text\n1,"a, b"\n\n2,c\n', limit=10)
    assert table.columns == ("id", "text")
    assert table.rows == ({"id": "1", "text": "a, b"}, {"id": "2", "text": "c"})
    assert table.total_rows == 2


def test_the_table_keeps_at_most_limit_rows_but_counts_all() -> None:
    table = parse_case_table("id\n1\n2\n3\n", limit=2)
    assert [row["id"] for row in table.rows] == ["1", "2"]
    assert table.total_rows == 3


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "is empty"),
        ("id,id\n1,2\n", "twice"),
        ("id,two words\n1,2\n", "not a usable name"),
        ("1id\n1\n", "not a usable name"),
        ("id,text\n1\n", "has 1 values"),
    ],
)
def test_a_table_that_is_not_usable_says_why(text: str, fragment: str) -> None:
    with pytest.raises(CaseTableError, match=fragment):
        parse_case_table(text, limit=10)


def test_oracle_rows_become_text_columns() -> None:
    row = case_row_of({"id": 3, "ok": True, "gone": None, "ratio": 0.5, "tags": ["a"], "n": "x"})
    assert row == {"id": "3", "ok": "true", "gone": "", "ratio": "0.5", "tags": '["a"]', "n": "x"}


def test_a_shown_case_is_cut_to_the_limit() -> None:
    shown = shown_case({"text": "x" * (CASE_TEXT_MAX_CHARS + 50), "id": "1"})
    assert shown == {"text": "x" * CASE_TEXT_MAX_CHARS, "id": "1"}


def scenario_view(oracles: tuple[OracleView, ...] = ()) -> ScenarioBundleView:
    manifest = {"roles": [{"id": "staff"}], "interfaces": [{"id": "chat_sse", "kind": "sse"}]}
    return build_scenario_view(manifest, [], oracles)


def validated(document: dict[str, Any], oracles: tuple[OracleView, ...] = ()) -> ScenarioCheck:
    text = yaml.safe_dump(document, sort_keys=False)
    return validate_scenario_text(text, scenario_view(oracles))


def labelled_oracle() -> OracleView:
    return OracleView(
        name="labelled_cases",
        approval=OracleApproval.approved,
        params_schema={"type": "object", "properties": {}},
        gold_keys=frozenset(),
    )


def pairs(issues: list[Any]) -> list[tuple[str, str]]:
    return [(issue.code, issue.pointer) for issue in issues]


def test_a_scenario_that_uses_its_cases_is_valid() -> None:
    check = validated(scenario())
    assert check.validation.errors == []
    assert "cases_not_referenced" not in [issue.code for issue in check.validation.warnings]
    assert check.parsed is not None
    assert check.parsed["cases"]["from"] == {"seed_file": "seeds/cases.csv"}


def test_a_case_reference_without_a_cases_section_is_an_error() -> None:
    document = scenario()
    del document["cases"]
    check = validated(document)
    assert ("case_without_cases", "/steps/0/request/path") in pairs(check.validation.errors)


def test_a_case_reference_outside_the_steps_is_an_error() -> None:
    check = validated(scenario(title="Tickets ${case.id}"))
    assert pairs(check.validation.errors) == [("case_reference_not_available", "/title")]


def test_a_malformed_case_reference_is_an_error() -> None:
    bad = step(request={"method": "GET", "path": "/tickets/${case.}"})
    check = validated(scenario(steps=[bad]))
    assert pairs(check.validation.errors) == [("invalid_case_reference", "/steps/0/request/path")]


def test_cases_that_no_step_uses_get_a_warning() -> None:
    plain = {"adapter": "http", "request": {"method": "GET", "path": "/tickets"}}
    check = validated(scenario(steps=[plain]))
    assert check.validation.errors == []
    assert ("cases_not_referenced", "/cases") in pairs(check.validation.warnings)


def test_an_oracle_source_must_be_an_oracle_of_the_bundle() -> None:
    document = scenario(cases={"from": {"oracle": "labelled_cases"}, "min_rate": 0.9})
    unknown = validated(document)
    assert pairs(unknown.validation.errors) == [("unknown_oracle", "/cases/from/oracle")]
    known = validated(document, (labelled_oracle(),))
    assert known.validation.errors == []


def analyse(files: Mapping[str, bytes]) -> BundleAnalysis:
    loaded = load_manifest(files["manifest.yaml"].decode("utf-8"), MANIFEST_LIMIT)
    return validate_bundle(loaded, files, True, MANIFEST_LIMIT)


def bundle(csv_text: str | None, **overrides: Any) -> Files:
    files = gracie_like(DEFAULT_TARGET_TOKEN)
    document = scenario(feature_id=FEATURE, **overrides)
    files[SCENARIO_PATH] = yaml.safe_dump(document, sort_keys=False).encode("utf-8")
    if csv_text is not None:
        files["seeds/cases.csv"] = csv_text.encode("utf-8")
    return files


def case_problems(analysis: BundleAnalysis) -> list[Any]:
    return [
        problem
        for problem in [*analysis.errors, *analysis.warnings]
        if problem.code.startswith(("case_", "cases_"))
    ]


def test_a_bundle_whose_table_fits_the_scenario_has_no_case_problems() -> None:
    analysis = analyse(bundle("id,text,label\n1,a,x\n2,b,y\n"))
    assert case_problems(analysis) == []


def test_a_missing_seed_file_is_an_error_at_the_scenario() -> None:
    problems = case_problems(analyse(bundle(None)))
    assert [(item.code, item.file, item.pointer) for item in problems] == [
        ("cases_file_missing", SCENARIO_PATH, "/cases/from/seed_file")
    ]


def test_a_column_the_table_lacks_is_a_warning_at_the_reference() -> None:
    problems = case_problems(analyse(bundle("id,text\n1,a\n")))
    assert [(item.code, item.severity, item.pointer) for item in problems] == [
        ("case_column_unknown", "warning", "/steps/0/expect/fields/0/equals")
    ]
    assert "label" in problems[0].message


def test_a_table_that_cannot_be_read_is_an_error() -> None:
    problems = case_problems(analyse(bundle("id,id\n1,2\n")))
    assert [item.code for item in problems] == ["cases_file_invalid"]


def test_an_empty_table_and_a_table_over_max_are_warnings() -> None:
    empty = case_problems(analyse(bundle("id,text,label\n")))
    assert [item.code for item in empty] == ["cases_file_empty"]
    cases = {"from": {"seed_file": "seeds/cases.csv"}, "max": 1, "min_rate": 0.9}
    over = case_problems(analyse(bundle("id,text,label\n1,a,x\n2,b,y\n", cases=cases)))
    assert [(item.code, item.pointer) for item in over] == [("cases_over_max", "/cases/max")]


def measure(rate: float) -> CaseMeasure:
    return CaseMeasure(
        total=50,
        passed=round(rate * 50),
        rate=rate,
        min_rate=0.95,
        failing=[CaseFailure(index=0, case={"id": "1"}, reason="wrong label")],
        failing_total=50 - round(rate * 50),
    )


def verdict(status: VerdictStatus, rate: float | None = None) -> Verdict:
    return Verdict(
        status=status,
        tier=VerdictTier.code,
        confidence=1.0,
        reason_code="cases",
        reason="a reason",
        skip_reason=None,
        measure=None if rate is None else measure(rate),
    )


def test_attempts_that_agree_keep_the_measure_of_the_first() -> None:
    first = verdict(VerdictStatus.fail, 0.84)
    second = verdict(VerdictStatus.fail, 0.9)
    assert aggregate_attempt_verdicts([first, second]).measure == first.measure


def test_a_flaky_scenario_carries_the_measure_of_the_first_failing_attempt() -> None:
    passing = verdict(VerdictStatus.pass_, 0.98)
    failing = verdict(VerdictStatus.fail, 0.84)
    flaky = aggregate_attempt_verdicts([passing, failing])
    assert flaky.status is VerdictStatus.flaky
    assert flaky.measure == failing.measure


def test_a_failure_beside_an_uncertain_attempt_decides_with_its_measure() -> None:
    uncertain = verdict(VerdictStatus.uncertain)
    failing = verdict(VerdictStatus.fail, 0.84)
    decided = aggregate_attempt_verdicts([uncertain, failing])
    assert decided.status is VerdictStatus.fail
    assert decided.measure == failing.measure


def test_an_uncertain_rollup_carries_the_measure_of_the_first_attempt() -> None:
    passing = verdict(VerdictStatus.pass_, 0.98)
    uncertain = verdict(VerdictStatus.uncertain)
    decided = aggregate_attempt_verdicts([passing, uncertain])
    assert decided.status is VerdictStatus.uncertain
    assert decided.measure == passing.measure


def test_a_measured_verdict_is_not_replaced_by_a_step_relabel() -> None:
    stored = verdict(VerdictStatus.fail, 0.84)
    step_fail = verdict(VerdictStatus.fail)
    step_pass = verdict(VerdictStatus.pass_)
    assert refreshed_attempt_verdict(stored, [step_fail], [step_pass]) == stored
