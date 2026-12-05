import json
from datetime import UTC, datetime
from uuid import UUID

from tessa_api.schemas.enums import VerdictStatus
from tessa_api.schemas.measure import CaseFailure, CaseMeasure
from tessa_api.schemas.reports import MeasuredScenario, RunReport
from tessa_api.schemas.run_stats import CostPercentiles, LatencyPercentiles, RunStats, TierMix
from tessa_api.services.evidence_pack_html import render_evidence_html
from tessa_api.services.report_html import format_rate, render_report_html
from tests.test_evidence_pack import make_pack, make_run, make_trust

BASE_URL = "https://tessa.example.test/"
NOW = datetime(2026, 11, 18, 9, 30, tzinfo=UTC)
SCENARIO_ID = UUID("00000000-0000-4000-8000-0000000000e5")
SECTION_HEADING = "<h2>Scenarios over a table of cases</h2>"


def make_failure(index: int, reason: str = "answer was wrong") -> CaseFailure:
    return CaseFailure(index=index, case={"room": f"10{index}", "nights": "2"}, reason=reason)


def make_measure(
    failing: list[CaseFailure] | None = None,
    failing_total: int | None = None,
    min_rate: float | None = 0.95,
) -> CaseMeasure:
    shown = [make_failure(3), make_failure(7)] if failing is None else failing
    return CaseMeasure(
        total=50,
        passed=42,
        rate=0.84,
        min_rate=min_rate,
        failing=shown,
        failing_total=len(shown) if failing_total is None else failing_total,
    )


def make_measured(
    measure: CaseMeasure | None = None, title: str = "Quoted price over 50 bookings"
) -> MeasuredScenario:
    return MeasuredScenario(
        scenario_id=SCENARIO_ID,
        title=title,
        verdict_status=VerdictStatus.fail,
        measure=make_measure() if measure is None else measure,
    )


def make_report(measured: list[MeasuredScenario]) -> RunReport:
    run = make_run()
    return RunReport(
        run=run,
        stats=RunStats(
            k=1,
            pass_hat_k=0.5,
            flaky_rate=0.0,
            open_findings=0,
            families=[],
            invariants=[],
            latency_ms=LatencyPercentiles(p50=120, p90=300, p99=900),
            cost_usd=CostPercentiles(total=0.4, p50=0.1, p90=0.2),
            tiers=TierMix(code=5, laya=1, judge=0, human=0),
        ),
        findings=[],
        diff=None,
        config_snapshot=run.config_snapshot,
        trust=make_trust(),
        measured_scenarios=measured,
        generated_at=NOW,
    )


def test_the_run_report_shows_the_rate_the_threshold_and_the_status() -> None:
    html = render_report_html(make_report([make_measured()]), BASE_URL)

    assert SECTION_HEADING in html
    assert "<td>Quoted price over 50 bookings</td>" in html
    assert "<td>42 of 50 cases (84%), threshold 95%</td>" in html
    assert '<span class="bad">fail</span>' in html


def test_the_run_report_lists_the_failing_cases_with_their_columns_and_reason() -> None:
    html = render_report_html(make_report([make_measured()]), BASE_URL)

    assert '<th scope="col">Index</th>' in html
    assert "<td>3</td><td>room=103, nights=2</td><td>answer was wrong</td>" in html
    assert "<td>7</td><td>room=107, nights=2</td><td>answer was wrong</td>" in html
    assert "more not shown" not in html


def test_the_run_report_shows_at_most_twenty_cases_and_counts_the_rest() -> None:
    failing = [make_failure(index) for index in range(25)]
    measure = make_measure(failing=failing, failing_total=30)

    html = render_report_html(make_report([make_measured(measure)]), BASE_URL)

    assert "<td>19</td>" in html
    assert "<td>20</td><td>room=1020" not in html
    assert "10 more not shown" in html


def test_the_run_report_gives_every_scenario_its_own_table() -> None:
    measured = [make_measured(title="Quoted price"), make_measured(title="Tax per night")]

    html = render_report_html(make_report(measured), BASE_URL)

    assert html.count(SECTION_HEADING) == 1
    assert html.count('<th scope="col">Scenario</th>') == 2
    assert html.count('<th scope="col">Reason</th>') == 2


def test_the_run_report_says_when_a_scenario_has_no_threshold() -> None:
    measure = make_measure(min_rate=None)

    html = render_report_html(make_report([make_measured(measure)]), BASE_URL)

    assert "<td>42 of 50 cases (84%), no threshold</td>" in html


def test_a_scenario_whose_cases_all_passed_has_no_failing_table() -> None:
    measure = CaseMeasure(total=10, passed=10, rate=1.0, min_rate=0.9, failing=[], failing_total=0)

    html = render_report_html(make_report([make_measured(measure)]), BASE_URL)

    assert "<td>10 of 10 cases (100%), threshold 90%</td>" in html
    assert '<th scope="col">Index</th>' not in html


def test_text_from_the_cases_is_escaped() -> None:
    hostile = CaseFailure(
        index=0, case={"note": "<script>alert(1)</script>"}, reason="<b>bad</b> total"
    )
    measure = make_measure(failing=[hostile])

    html = render_report_html(make_report([make_measured(measure)]), BASE_URL)

    assert "<script>alert" not in html
    assert "note=&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;b&gt;bad&lt;/b&gt; total" in html


def test_a_report_without_measured_scenarios_has_no_such_section() -> None:
    html = render_report_html(make_report([]), BASE_URL)

    assert SECTION_HEADING not in html


def test_a_report_stored_before_the_field_existed_still_parses() -> None:
    document = json.loads(make_report([make_measured()]).model_dump_json(by_alias=True))
    del document["measured_scenarios"]

    report = RunReport.model_validate(document)

    assert report.measured_scenarios == []


def test_a_stored_report_keeps_the_measure() -> None:
    document = make_report([make_measured()]).model_dump_json(by_alias=True)

    report = RunReport.model_validate_json(document)

    [item] = report.measured_scenarios
    assert item.measure.failing_total == 2
    assert item.verdict_status is VerdictStatus.fail


def test_the_evidence_pack_shows_the_same_section() -> None:
    html = render_evidence_html(make_pack(), BASE_URL, [make_measured()])

    assert SECTION_HEADING in html
    assert "<td>42 of 50 cases (84%), threshold 95%</td>" in html
    assert "<td>3</td><td>room=103, nights=2</td><td>answer was wrong</td>" in html


def test_the_evidence_pack_has_no_such_section_without_measured_scenarios() -> None:
    assert SECTION_HEADING not in render_evidence_html(make_pack(), BASE_URL)


def test_a_rate_is_never_rounded_up_to_a_full_pass() -> None:
    assert format_rate(0.84) == "84%"
    assert format_rate(0.946) == "94.6%"
    assert format_rate(1.0) == "100%"
    assert format_rate(0.9996) == "99.9%"
    assert format_rate(0.0) == "0%"
