"""Orchestration of `tessa run`: select scenarios, drive their attempts, compose the verdicts.

Every attempt goes through `tessa_worker.engine.loop.drive_attempt`, the same function the platform
worker calls, with a `LocalStepSink` in place of the database sink. What this module adds is only
what the platform does around the loop in the `RunScenario` workflow:

- k attempts per scenario, in order, stopping after an attempt that was skipped;
- the verdict of the scenario is `aggregate_attempt_verdicts` over the attempt verdicts.

Grading is limited to code: tier 0 checks, oracle gold values and database checks. A scenario that
the platform would hand to Laya or the judge cannot pass here; see `model_grading_reason`.
"""

import asyncio
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import AdapterKind, RunScenarioStatus, VerdictStatus
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.temporal import AttemptResult
from tessa_api.services.probe_specs import BUNDLE_PROBE_CHECK
from tessa_worker.activities.drive_ports import AdapterOpener, StepHooks
from tessa_worker.adapters.auth import ResolvedEnvironment
from tessa_worker.adapters.browser import BrowserRuntime
from tessa_worker.checks.tier0 import evaluate_tier0
from tessa_worker.cli.bundle_loader import BundleLoadError, LocalBundle, LocalScenario, load_bundle
from tessa_worker.cli.local_case_rows import LocalCaseRows
from tessa_worker.cli.local_env import LocalEnvironmentError, load_local_environment
from tessa_worker.cli.local_opener import (
    LocalAdapterOpener,
    LocalEngineSettings,
    build_local_registry,
    start_local_browser_runtime,
)
from tessa_worker.cli.local_truth import LocalStepChecks, LocalTruth
from tessa_worker.engine.cases import CaseRowSource, drive_case_table
from tessa_worker.engine.contracts import AttemptProgress, AttemptSpec, EngineParts
from tessa_worker.engine.local_report import LocalRun, ScenarioOutcome
from tessa_worker.engine.local_sink import LocalStepSink
from tessa_worker.engine.loop import drive_attempt
from tessa_worker.engine.report_files import scenario_steps_dir, write_junit, write_run_json
from tessa_worker.grading.escalation import GRADING_UNAVAILABLE
from tessa_worker.truth.clock import manifest_timezone
from tessa_worker.verdicts import aggregate_attempt_verdicts, uncertain_verdict

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNCERTAIN = 2
EXIT_ERROR = 3

DEFAULT_OUT_DIR = "tessa-results"
MAX_DETAILS = 20
NO_FEATURE = "no-feature"
MODEL_GRADING_SUFFIX = (
    "; the command line grades with code only, so this scenario cannot be reported as a pass"
)

OutcomeListener = Callable[[ScenarioOutcome], None]


class RunnerError(Exception):
    """The run cannot start or cannot go on. `details` holds extra lines for the person."""

    def __init__(self, message: str, details: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.details = tuple(details)


@dataclass(frozen=True, slots=True)
class RunOptions:
    path: Path
    base_url: str
    env_file: Path | None = None
    out_dir: Path = Path(DEFAULT_OUT_DIR)
    k: int = 1
    role: str | None = None
    scenario_keys: tuple[str, ...] = ()
    timeout_seconds: int | None = None
    seed: bool = True


def exit_code_of(run: LocalRun) -> int:
    """0 every scenario passed, 1 one failed, 2 nothing failed but one is not a pass."""
    statuses = {outcome.verdict.status for outcome in run.scenarios}
    if VerdictStatus.fail in statuses:
        return EXIT_FAIL
    if not run.scenarios or statuses - {VerdictStatus.pass_}:
        return EXIT_UNCERTAIN
    return EXIT_PASS


def aggregate_attempts(attempts: Sequence[AttemptResult]) -> Verdict:
    """The verdict of a scenario over its attempts, by the platform's own rule.

    The platform composes it in `tessa_worker.workflows.run_scenario.summarize_scenario`, which
    calls `aggregate_attempt_verdicts` (`tessa_api.services.verdict_rollup`) on the attempt verdicts
    that exist; `tessa_api.services.verdicts.scenario_verdict` is the same call. All attempts pass:
    pass. Passes and failures: flaky. Otherwise a failure, then an uncertain attempt, decides.
    """
    return aggregate_attempt_verdicts(
        [attempt.verdict for attempt in attempts if attempt.verdict is not None]
    )


def model_grading_reason(manifest: BundleManifest, scenario: ScenarioDoc) -> str | None:
    """Why the platform would grade this scenario above code, or None when code decides alone.

    Two things are recognised without any model: a step with a `free_text` expectation, and a
    feature that lists an invariant which the bundle declares with `check: probe` (the platform
    answers those with Laya probes).
    """
    for index, step in enumerate(scenario.steps):
        free_text = step.expect.free_text
        if free_text is not None and free_text.strip():
            return f"step {index + 1} has a free_text expectation, which needs Laya or the judge"
    feature = next((item for item in manifest.features if item.id == scenario.feature_id), None)
    if feature is None:
        return None
    probes = {item.id for item in manifest.invariants if item.check == BUNDLE_PROBE_CHECK}
    for invariant_id in feature.invariants:
        if invariant_id in probes:
            return f"invariant {invariant_id} is checked by a probe, which needs Laya"
    return None


def without_model_grading(result: AttemptResult, reason: str | None) -> AttemptResult:
    """A pass that needed Laya or the judge becomes uncertain; a failure stays a failure."""
    verdict = result.verdict
    if reason is None or verdict is None or verdict.status is not VerdictStatus.pass_:
        return result
    uncertain = uncertain_verdict(GRADING_UNAVAILABLE, reason + MODEL_GRADING_SUFFIX)
    return result.model_copy(
        update={"verdict": uncertain.model_copy(update={"measure": verdict.measure})}
    )


def redacted_attempt(result: AttemptResult, redact: Callable[[str], str]) -> AttemptResult:
    verdict = result.verdict
    shown = (
        verdict
        if verdict is None or verdict.reason is None
        else verdict.model_copy(update={"reason": redact(verdict.reason)})
    )
    error = None if result.error is None else redact(result.error)
    return result.model_copy(update={"verdict": shown, "error": error})


def public_base_url(url: str) -> str:
    """The base URL as it may appear in a report: no credentials, no query."""
    parts = urlsplit(url.strip())
    if parts.username is None and parts.password is None:
        return url.strip()
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def steps_key_of(scenario: LocalScenario) -> str:
    return scenario.doc.id or scenario.doc.title


def steps_dir_of(scenario: LocalScenario) -> str:
    return scenario_steps_dir(steps_key_of(scenario), scenario.role, scenario.interface_id)


def load_runnable_bundle(path: Path) -> LocalBundle:
    try:
        bundle = load_bundle(path)
    except BundleLoadError as error:
        raise RunnerError(str(error), error.problems[:MAX_DETAILS]) from None
    if not bundle.valid:
        raise RunnerError(
            f"the bundle has {len(bundle.errors)} error(s); run `tessa validate` to see them all",
            bundle.errors[:MAX_DETAILS],
        )
    return bundle


def load_environment(
    bundle: LocalBundle, options: RunOptions, process_env: Mapping[str, str]
) -> ResolvedEnvironment:
    try:
        return load_local_environment(
            manifest=bundle.manifest,
            env_file=options.env_file,
            process_env=process_env,
            base_url=options.base_url,
        )
    except LocalEnvironmentError as error:
        raise RunnerError(str(error)) from None


def select_scenarios(
    bundle: LocalBundle, role: str | None, keys: Sequence[str]
) -> list[LocalScenario]:
    chosen = list(bundle.scenarios)
    if not chosen:
        raise RunnerError("the bundle has no scenario files, so there is nothing to run")
    if keys:
        known = {scenario.key for scenario in chosen}
        unknown = [key for key in dict.fromkeys(keys) if key not in known]
        if unknown:
            raise RunnerError(
                f"no scenario has the key {', '.join(unknown)}",
                [f"known keys: {', '.join(sorted(known))}"],
            )
        wanted = set(keys)
        chosen = [scenario for scenario in chosen if scenario.key in wanted]
    if role is not None:
        chosen = [scenario for scenario in chosen if scenario.role == role]
    if not chosen:
        raise RunnerError("no scenario matches --role and --scenario")
    folders = Counter(steps_dir_of(scenario) for scenario in chosen)
    clashes = sorted(folder for folder, count in folders.items() if count > 1)
    if clashes:
        raise RunnerError(
            "two scenarios would write their steps to the same folder; give each an `id`",
            clashes,
        )
    return chosen


def needs_browser(manifest: BundleManifest, scenarios: Sequence[LocalScenario]) -> bool:
    kinds = {interface.id: interface.kind for interface in manifest.interfaces}
    return any(kinds.get(scenario.interface_id) is AdapterKind.browser for scenario in scenarios)


class ScenarioRunner:
    """Runs the attempts of scenarios one after another and composes their verdicts."""

    def __init__(
        self,
        *,
        manifest: BundleManifest,
        opener: AdapterOpener,
        hooks: StepHooks,
        out_dir: Path,
        k: int,
        timeout_override: int | None,
        default_timeout: int,
        redact: Callable[[str], str],
        case_rows: CaseRowSource | None = None,
    ) -> None:
        self.manifest = manifest
        self.opener = opener
        self.hooks = hooks
        self.out_dir = out_dir
        self.k = k
        self.timeout_override = timeout_override
        self.default_timeout = default_timeout
        self.redact = redact
        self.case_rows = case_rows
        self.run_id = uuid4()
        self.target_id = uuid4()
        self.bundle_id = uuid4()

    async def run(self, scenario: LocalScenario) -> ScenarioOutcome:
        grading_reason = model_grading_reason(self.manifest, scenario.doc)
        run_scenario_id = uuid4()
        attempts: list[AttemptResult] = []
        for number in range(1, self.k + 1):
            result = await self.attempt(scenario, run_scenario_id, number, grading_reason)
            attempts.append(result)
            if result.status is RunScenarioStatus.skipped:
                break
        steps_dir = steps_dir_of(scenario)
        return ScenarioOutcome(
            scenario_key=scenario.key,
            title=scenario.title,
            feature_id=scenario.feature_id or NO_FEATURE,
            family=scenario.family,
            role=scenario.role,
            interface_id=scenario.interface_id,
            file=scenario.file,
            attempts=tuple(attempts),
            verdict=aggregate_attempts(attempts),
            steps_dir=steps_dir if (self.out_dir / steps_dir).is_dir() else None,
        )

    async def attempt(
        self,
        scenario: LocalScenario,
        run_scenario_id: UUID,
        number: int,
        grading_reason: str | None,
    ) -> AttemptResult:
        doc = scenario.doc
        spec = AttemptSpec(
            run_id=self.run_id,
            run_scenario_id=run_scenario_id,
            attempt=number,
            read_only=False,
            target_id=self.target_id,
            bundle_id=self.bundle_id,
            role=scenario.role,
            interface_id=scenario.interface_id,
            scenario=doc,
            scenario_title=doc.title,
            timeout_seconds=self.timeout_override or doc.timeout_seconds or self.default_timeout,
            browser_session_id=uuid4(),
        )
        parts = EngineParts(
            adapters=self.opener,
            tier0=evaluate_tier0,
            hooks=self.hooks,
            sink=LocalStepSink(self.out_dir, spec),
        )
        progress = AttemptProgress()
        if doc.cases is not None:
            result = await drive_case_table(spec, parts, progress, self.case_rows)
        else:
            result = await drive_attempt(spec, parts, progress)
        return redacted_attempt(without_model_grading(result, grading_reason), self.redact)


async def reset_seed(options: RunOptions, truth: LocalTruth, notes: list[str]) -> None:
    if not truth.has_seed:
        notes.append("the bundle declares no seed reset script, so the data was not reset")
        return
    if not options.seed:
        notes.append("the seed was not reset because --no-seed was given")
        return
    outcome = await truth.reset_seed()
    if not outcome.ok:
        raise RunnerError(f"the seed reset failed, so no scenario was run: {outcome.message}")
    notes.append(outcome.message)


async def execute(
    options: RunOptions,
    bundle: LocalBundle,
    environment: ResolvedEnvironment,
    scenarios: Sequence[LocalScenario],
    on_outcome: OutcomeListener | None,
) -> LocalRun:
    started_at = datetime.now(UTC)
    settings = LocalEngineSettings()
    truth = LocalTruth(bundle, environment, settings, started_at)
    browser: BrowserRuntime | None = None
    notes: list[str] = []
    outcomes: list[ScenarioOutcome] = []
    try:
        await reset_seed(options, truth, notes)
        if needs_browser(bundle.manifest, scenarios):
            browser = await start_local_browser_runtime(settings)
            if browser is None:
                notes.append("the browser could not be started, so browser scenarios were skipped")
        runner = ScenarioRunner(
            manifest=bundle.manifest,
            opener=LocalAdapterOpener(
                bundle, environment, settings, build_local_registry(), browser
            ),
            hooks=truth.hooks,
            out_dir=options.out_dir,
            k=options.k,
            timeout_override=options.timeout_seconds,
            default_timeout=settings.scenario_timeout_seconds,
            redact=environment.new_redactor().redact_text,
            case_rows=LocalCaseRows(
                bundle.files,
                LocalStepChecks(truth.oracles, started_at, manifest_timezone(bundle.manifest)),
            ),
        )
        for scenario in scenarios:
            outcome = await runner.run(scenario)
            outcomes.append(outcome)
            if on_outcome is not None:
                on_outcome(outcome)
    finally:
        if browser is not None:
            await browser.stop()
        await truth.close()
    return LocalRun(
        bundle_dir=str(bundle.root),
        base_url=public_base_url(options.base_url),
        k=options.k,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        scenarios=tuple(outcomes),
        notes=tuple(notes),
    )


def run_local(
    options: RunOptions,
    process_env: Mapping[str, str],
    on_outcome: OutcomeListener | None = None,
) -> LocalRun:
    """Load, run and write report.json and junit.xml. Raises `RunnerError` before any scenario."""
    bundle = load_runnable_bundle(options.path)
    environment = load_environment(bundle, options, process_env)
    scenarios = select_scenarios(bundle, options.role, options.scenario_keys)
    run = asyncio.run(execute(options, bundle, environment, scenarios, on_outcome))
    write_run_json(run, options.out_dir)
    write_junit(run, options.out_dir)
    return run


def outcome_line(outcome: ScenarioOutcome) -> str:
    verdict = outcome.verdict
    head = f"{verdict.status.value:<9} {outcome.title} [{outcome.role}/{outcome.interface_id}]"
    if verdict.status is VerdictStatus.pass_:
        return head
    reason = " ".join((verdict.reason or verdict.reason_code or "").split())
    return f"{head}: {reason}" if reason else head


def summary_lines(run: LocalRun, out_dir: Path) -> list[str]:
    counts = Counter(outcome.verdict.status for outcome in run.scenarios)
    totals = ", ".join(f"{counts[status]} {status.value}" for status in VerdictStatus)
    lines = [f"note: {note}" for note in run.notes]
    lines.append(f"{len(run.scenarios)} scenario(s): {totals}")
    lines.append(f"results: {out_dir}")
    return lines
