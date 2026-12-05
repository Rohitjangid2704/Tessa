import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, Template

from tessa_api.schemas.enums import Severity
from tessa_api.schemas.evidence_pack import EvidenceFailure, EvidenceKnownGap, EvidencePack
from tessa_api.schemas.reports import MeasuredScenario, TrustBlock
from tessa_api.schemas.traceability import (
    TraceabilityCriterion,
    TraceabilityScenario,
    TraceabilityView,
)
from tessa_api.services.report_html import (
    MEASURED_HEADING,
    NOT_AVAILABLE,
    SEVERITY_ORDER,
    STATUS_TONES,
    TEMPLATE_DIRECTORY,
    Cell,
    MeasuredBlock,
    Section,
    Table,
    Tile,
    badge_cell,
    format_percent,
    format_time,
    measured_blocks,
    text_cell,
    verdict_cell,
)

TEMPLATE_NAME = "evidence_pack.html.j2"
TRACEABILITY_ROWS_MAX = 2000
FAILURES_MAX = 500
KNOWN_GAP_ROWS_MAX = 500
DECISION_TABLE_ROWS_MAX = 500
NO_REASON = "no reason recorded"
BROKEN_REQUIREMENT_NOTE = "Accepted although the app breaks this criterion"


@dataclass(frozen=True, slots=True)
class FailureView:
    title: str
    href: str
    severity: str
    severity_css: str
    finding_class: str
    status: str
    scenario: str
    criteria: str
    opinion: str | None
    confidence: str | None
    root_cause: str | None
    files: tuple[str, ...]
    commit: str | None
    text: str | None


@dataclass(frozen=True, slots=True)
class EvidenceView:
    title: str
    status: str
    status_css: str
    subtitle: str
    run_url: str
    generated_at: str
    schema_version: int
    tiles: tuple[Tile, ...]
    decision: tuple[Section, ...]
    trust: Section
    traceability: tuple[Section, ...]
    measured_heading: str
    measured: tuple[MeasuredBlock, ...]
    failures: tuple[FailureView, ...]
    failures_omitted: int
    known_gaps: Section


def humanize(name: str) -> str:
    return name.replace("_", " ").capitalize()


def plain_text(value: object) -> str:
    if value is None:
        return NOT_AVAILABLE
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Mapping):
        pairs = (f"{humanize(str(key))}: {plain_text(item)}" for key, item in value.items())
        return ", ".join(pairs)
    if isinstance(value, list):
        return ", ".join(plain_text(item) for item in value) or "none"
    return str(value)


def is_record_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(i, Mapping) for i in value)


def record_table(records: Sequence[Mapping[str, Any]]) -> Table:
    columns = list(dict.fromkeys(key for record in records for key in record))
    rows = tuple(
        tuple(text_cell(plain_text(record.get(column))) for column in columns)
        for record in records[:DECISION_TABLE_ROWS_MAX]
    )
    return Table(
        tuple(humanize(column) for column in columns),
        rows,
        omitted=max(len(records) - DECISION_TABLE_ROWS_MAX, 0),
    )


def decision_sections(decision: Mapping[str, Any]) -> tuple[Section, ...]:
    facts = [(key, value) for key, value in decision.items() if not is_record_list(value)]
    sections: list[Section] = []
    if facts:
        rows = tuple(
            (text_cell(humanize(key)), text_cell(plain_text(value))) for key, value in facts
        )
        table = Table(("Measure", "Value"), rows)
        sections.append(Section("", table, ""))
    for key, value in decision.items():
        if is_record_list(value):
            sections.append(Section(humanize(key), record_table(value), ""))
    if not sections:
        sections.append(Section("", None, "The gate returned no details."))
    return tuple(sections)


def trust_section(trust: TrustBlock) -> Section:
    power = (
        NOT_AVAILABLE
        if trust.suite_power is None
        else f"{format_percent(trust.suite_power)} of {trust.mutants} mutants killed"
    )
    agreement = (
        f"too few labels ({trust.judge_labels})"
        if trust.judge_agreement is None
        else f"kappa {trust.judge_agreement:.2f} over {trust.judge_labels} labels"
    )
    tiers = trust.verdicts_by_tier
    rows = (
        ("Suite power", power, f"latest mutation run {format_time(trust.mutation_measured_at)}"),
        ("Judge agreement", agreement, "the judge against human labels"),
        (
            "Verdicts by tier",
            f"code {tiers.code}, Laya {tiers.laya}, judge {tiers.judge}, human {tiers.human}",
            f"{trust.uncertain} still uncertain; uncertain never counts as a pass",
        ),
        ("Pass^k", format_percent(trust.pass_hat_k), "scenarios whose k attempts all passed"),
        ("Flaky rate", format_percent(trust.flaky_rate), "scenarios with a flaky verdict"),
    )
    table = Table(
        ("Measure", "Value", "Basis"),
        tuple(tuple(Cell(text) for text in row) for row in rows),
    )
    return Section("", table, "")


def scenario_label(scenario: TraceabilityScenario) -> str:
    return scenario.title if scenario.key is None else f"{scenario.title} ({scenario.key})"


def scenario_cells(scenario: TraceabilityScenario) -> tuple[Cell, ...]:
    detail = BROKEN_REQUIREMENT_NOTE if scenario.broken_requirement else None
    return (
        Cell(scenario_label(scenario), detail=detail),
        text_cell(scenario.status.value),
        verdict_cell(scenario.last_verdict),
    )


def criterion_rows(criterion: TraceabilityCriterion) -> list[tuple[Cell, ...]]:
    origin = criterion.origin.kind.value.replace("_", " ")
    leading = (
        Cell(criterion.id),
        Cell(criterion.statement, detail=f"{criterion.feature_id}, from a {origin}"),
    )
    if not criterion.scenarios:
        return [
            (
                *leading,
                Cell("No scenario proves this criterion", css="muted"),
                text_cell(NOT_AVAILABLE),
                badge_cell("not proven", "warn"),
            )
        ]
    blank = (text_cell(""), text_cell(""))
    rows: list[tuple[Cell, ...]] = []
    for index, scenario in enumerate(criterion.scenarios):
        head = leading if index == 0 else blank
        rows.append((*head, *scenario_cells(scenario)))
    return rows


def traceability_note(view: TraceabilityView) -> str:
    coverage = view.coverage
    return (
        f"{coverage.cells_covered} of {coverage.cells_total} cells of the plan are covered; "
        f"{coverage.cells_proving_criteria} of them have an accepted scenario that proves a "
        f"criterion. {len(view.criteria_without_scenarios)} of {len(view.criteria)} criteria "
        f"have no live scenario."
    )


def criteria_section(view: TraceabilityView) -> Section:
    heading = "Criteria and the scenarios that prove them"
    if not view.criteria:
        return Section(heading, None, "The bundle declares no acceptance criteria.")
    rows = [row for criterion in view.criteria for row in criterion_rows(criterion)]
    table = Table(
        ("Criterion", "Statement", "Scenario", "Scenario status", "Last verdict"),
        tuple(rows[:TRACEABILITY_ROWS_MAX]),
        omitted=max(len(rows) - TRACEABILITY_ROWS_MAX, 0),
    )
    return Section(heading, table, "", traceability_note(view))


def unlinked_section(view: TraceabilityView) -> Section:
    heading = "Scenarios that prove no criterion"
    if not view.scenarios_without_criteria:
        return Section(heading, None, "Every accepted scenario cites a criterion.")
    table = Table(
        ("Scenario", "Scenario status", "Last verdict"),
        tuple(scenario_cells(item) for item in view.scenarios_without_criteria),
    )
    return Section(heading, table, "")


def failure_view(failure: EvidenceFailure, base_url: str) -> FailureView:
    explanation = failure.explanation
    return FailureView(
        title=failure.title,
        href=f"{base_url}/findings/{failure.finding_id}",
        severity=failure.severity.value,
        severity_css=f"sev-{failure.severity.value}",
        finding_class=failure.finding_class.value,
        status=failure.status.value,
        scenario=failure.scenario_title or NOT_AVAILABLE,
        criteria=", ".join(failure.criteria) or NOT_AVAILABLE,
        opinion=None if explanation is None else explanation.opinion.value.replace("_", " "),
        confidence=None if explanation is None else explanation.confidence.value,
        root_cause=None if explanation is None else explanation.root_cause,
        files=() if explanation is None else tuple(explanation.files),
        commit=None if explanation is None else explanation.commit,
        text=None if explanation is None else explanation.text,
    )


def ordered_failures(failures: Sequence[EvidenceFailure]) -> list[EvidenceFailure]:
    rank: dict[Severity, int] = {severity: index for index, severity in enumerate(SEVERITY_ORDER)}
    return sorted(failures, key=lambda item: rank[item.severity])


def known_gap_row(gap: EvidenceKnownGap, base_url: str) -> tuple[Cell, ...]:
    until = NOT_AVAILABLE if gap.waived_until is None else format_time(gap.waived_until)
    return (
        Cell(gap.title, href=f"{base_url}/findings/{gap.finding_id}"),
        text_cell(gap.reason or NO_REASON),
        text_cell(until),
        text_cell(gap.waived_by or NOT_AVAILABLE),
        badge_cell("expired", "bad") if gap.expired else badge_cell("valid", "ok"),
    )


def known_gap_section(gaps: Sequence[EvidenceKnownGap], base_url: str) -> Section:
    heading = ""
    if not gaps:
        return Section(heading, None, "The target has no known gap.")
    table = Table(
        ("Finding", "Reason", "Waived until", "Waived by", "Waiver"),
        tuple(known_gap_row(gap, base_url) for gap in gaps[:KNOWN_GAP_ROWS_MAX]),
        omitted=max(len(gaps) - KNOWN_GAP_ROWS_MAX, 0),
    )
    return Section(heading, table, "")


def tiles_of(pack: EvidencePack) -> tuple[Tile, ...]:
    traceability = pack.traceability
    expired = sum(1 for gap in pack.known_gaps if gap.expired)
    proven = len(traceability.criteria) - len(traceability.criteria_without_scenarios)
    return (
        Tile("Failures", str(len(pack.failures)), "not resolved or dismissed"),
        Tile("Known gaps", str(len(pack.known_gaps)), f"{expired} with an expired waiver"),
        Tile("Criteria with a scenario", f"{proven} of {len(traceability.criteria)}"),
        Tile("Suite power", format_percent(pack.trust.suite_power)),
        Tile("pass^k", format_percent(pack.trust.pass_hat_k)),
    )


def subtitle_of(pack: EvidencePack) -> str:
    run = pack.run
    bundle = NOT_AVAILABLE if pack.bundle_version is None else f"version {pack.bundle_version}"
    return (
        f"{run.kind.value} run of {pack.target_name}, bundle {bundle}, "
        f"started {format_time(run.started_at)}, finished {format_time(run.finished_at)}"
    )


def build_view(
    pack: EvidencePack, base_url: str, measured: Sequence[MeasuredScenario] = ()
) -> EvidenceView:
    root = base_url.rstrip("/")
    run = pack.run
    failures = ordered_failures(pack.failures)
    return EvidenceView(
        title=f"Tessa evidence pack for run {run.id}",
        status=run.status.value,
        status_css=STATUS_TONES.get(run.status, "info"),
        subtitle=subtitle_of(pack),
        run_url=f"{root}/runs/{run.id}",
        generated_at=format_time(pack.generated_at),
        schema_version=pack.schema_version,
        tiles=tiles_of(pack),
        decision=decision_sections(pack.gate.model_dump(mode="json")),
        trust=trust_section(pack.trust),
        traceability=(criteria_section(pack.traceability), unlinked_section(pack.traceability)),
        measured_heading=MEASURED_HEADING,
        measured=measured_blocks(measured),
        failures=tuple(failure_view(item, root) for item in failures[:FAILURES_MAX]),
        failures_omitted=max(len(failures) - FAILURES_MAX, 0),
        known_gaps=known_gap_section(pack.known_gaps, root),
    )


@functools.cache
def evidence_pack_template() -> Template:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATE_DIRECTORY),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    return environment.get_template(TEMPLATE_NAME)


def render_evidence_html(
    pack: EvidencePack, base_url: str, measured: Sequence[MeasuredScenario] = ()
) -> str:
    return evidence_pack_template().render(view=build_view(pack, base_url, measured))
