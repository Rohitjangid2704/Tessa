"""Seeds, gold points and database checks for `tessa run`, without a database of Tessa.

On the platform the oracle templates are rows, the oracle results are rows, the approval of an
oracle is a state a person sets, and the gold points of earlier steps are read back from the step
rows. Here the templates come from `oracle/` in the bundle folder, the results live only in memory,
and every oracle counts as approved because the files on the disk of the person who runs the
command are trusted. What runs a query, builds a gold point, judges an expectation or runs a seed
script is the platform's own code, imported unchanged:

- `truth.oracle_runner.execute_oracle` (read-only transaction, statement timeout, row limits,
  the python oracle sandbox), `truth.oracle_rendering.evaluate_gold_points`,
- `truth.db_expectation` and `truth.truth_verdicts` (the checks and the verdicts),
- `truth.gold` (interpolation of `${gold.key}`), `truth.seed_runner` and `truth.hash_command`,
- `services.truth_import.oracle_materials` (reads the sidecars and proves SQL read-only),
- `services.oracle_params` (parameter sources and validation).

Only the glue that reads or writes Tessa's own tables is written again here: `LocalOracles`
replaces `OracleService`, `LocalStepChecks` replaces `StepChecks`, `LocalTruthHooks` replaces
`TruthStepHooks`. They follow those classes step by step; when one changes, change the other.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo
from uuid import UUID, uuid4

from pydantic import JsonValue, ValidationError

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.common import Verdict
from tessa_api.schemas.enums import (
    OracleApproval,
    OracleLanguage,
    OracleResultStatus,
    VerdictStatus,
)
from tessa_api.schemas.oracles import DbCheck, GoldPoint
from tessa_api.schemas.scenario import ExpectDb, GoldFrom
from tessa_api.schemas.steps import Tier0Failure, Tier0Result
from tessa_api.services.gold_interpolation import UnknownGoldKeyError
from tessa_api.services.oracle_params import (
    ParameterSourceError,
    fill_parameter_sources,
    validate_oracle_params,
)
from tessa_api.services.truth_import import OracleMaterial, oracle_materials
from tessa_worker.activities.drive_ports import (
    PreparedStep,
    StepAssessment,
    StepContext,
    StepHooks,
)
from tessa_worker.activities.truth_hooks import (
    GOLD_ERROR_LIMIT,
    GOLD_POINTS_COLUMN,
    decided_columns,
    gold_references,
    needs_truth_checks,
)
from tessa_worker.adapters.auth import ResolvedEnvironment
from tessa_worker.adapters.base import StepRecord
from tessa_worker.adapters.errors import AdapterError
from tessa_worker.cli.bundle_loader import LocalBundle
from tessa_worker.cli.local_opener import LocalEngineSettings
from tessa_worker.truth.clock import manifest_timezone, utc_now
from tessa_worker.truth.db_expectation import evaluate_db_expectation, expectation_holds
from tessa_worker.truth.environment import seed_environment
from tessa_worker.truth.errors import SeedFailure
from tessa_worker.truth.gold import gold_mapping, gold_text_failures, interpolate_step
from tessa_worker.truth.hash_command import HashCommandRunner
from tessa_worker.truth.material import SEEDS_FOLDER, SeedFiles
from tessa_worker.truth.oracle_errors import OracleExecutionError, OracleFailureCode
from tessa_worker.truth.oracle_models import OracleExecution, OracleLimits, OracleRequest
from tessa_worker.truth.oracle_rendering import evaluate_gold_points
from tessa_worker.truth.oracle_runner import execute_oracle
from tessa_worker.truth.oracle_service import (
    DATABASE_KIND,
    POLL_INTERVAL_SECONDS,
    clipped,
    find_truth_source,
)
from tessa_worker.truth.sandbox import RenderError
from tessa_worker.truth.seed_runner import SeedRunner
from tessa_worker.truth.step_checks import (
    DbCheckOutcome,
    GoldResolution,
    blocked_check_outcome,
    interpolated_expectation,
)
from tessa_worker.truth.truth_verdicts import (
    ORACLE_ERROR,
    OracleStanding,
    db_checks_verdict,
    gold_unavailable_verdict,
    oracle_gate_verdict,
    oracle_not_found_verdict,
    oracle_truncated_verdict,
    params_invalid_verdict,
)
from tessa_worker.verdicts import uncertain_verdict

logger = logging.getLogger("tessa_worker.cli.truth")

DB_CHECKS_COLUMN = "db_checks"
SUCCESS_EXIT_CODE = 0


@dataclass(frozen=True, slots=True)
class SeedOutcome:
    ok: bool
    hash: str | None
    message: str


@dataclass(frozen=True, slots=True)
class Attempt:
    execution: OracleExecution | None
    error: str | None


@dataclass(frozen=True, slots=True)
class LocalOracleOutcome:
    result_id: UUID
    status: OracleResultStatus
    rows: list[dict[str, JsonValue]]
    rows_truncated: bool
    error: str | None


class LocalOracles:
    """Runs the oracles of the bundle; the in-memory twin of `OracleService`."""

    def __init__(
        self,
        manifest: BundleManifest,
        environment: ResolvedEnvironment,
        oracles: Mapping[str, OracleMaterial],
        limits: OracleLimits,
    ) -> None:
        self.manifest = manifest
        self.environment = environment
        self.oracles = oracles
        self.limits = limits
        self.redactor = environment.new_redactor()

    def find(self, name: str) -> OracleMaterial | None:
        return self.oracles.get(name)

    def resolved_params(
        self, oracle: OracleMaterial, params: Mapping[str, JsonValue]
    ) -> dict[str, JsonValue]:
        try:
            substituted = self.environment.substitute_json(dict(params))
        except AdapterError as error:
            raise OracleExecutionError(OracleFailureCode.environment_missing, str(error)) from None
        if not isinstance(substituted, dict):
            raise OracleExecutionError(
                OracleFailureCode.parameter_invalid, "params must be an object"
            )
        problems = validate_oracle_params(oracle.params_schema, substituted)
        if problems:
            first = problems[0]
            where = ".".join(str(part) for part in first.loc) or "params"
            raise OracleExecutionError(
                OracleFailureCode.parameter_invalid, f"parameter {where}: {first.message}"
            )
        return substituted

    def prepare_request(
        self, oracle: OracleMaterial, params: Mapping[str, JsonValue]
    ) -> OracleRequest:
        source = find_truth_source(self.manifest, oracle.truth_source)
        if source.kind != DATABASE_KIND:
            raise OracleExecutionError(
                OracleFailureCode.unsupported_source,
                f"truth source {source.id} is a {source.kind}; only databases are supported",
            )
        if oracle.language is OracleLanguage.sql and not oracle.read_only_verified:
            raise OracleExecutionError(
                OracleFailureCode.not_read_only,
                "the oracle lint could not prove this query read-only, so it is not executed",
            )
        try:
            dsn = self.environment.require(source.connection_env)
        except AdapterError as error:
            raise OracleExecutionError(OracleFailureCode.environment_missing, str(error)) from None
        return OracleRequest(
            language=oracle.language,
            source=oracle.source,
            dialect=source.dialect,
            dsn=dsn,
            params=self.resolved_params(oracle, params),
            limits=self.limits,
        )

    async def attempt(self, oracle: OracleMaterial, params: Mapping[str, JsonValue]) -> Attempt:
        try:
            return Attempt(await execute_oracle(self.prepare_request(oracle, params)), None)
        except OracleExecutionError as error:
            return Attempt(None, clipped(self.redactor.redact_text(error.message)))
        except Exception as error:
            logger.error("oracle_attempt_crashed", extra={"error": type(error).__name__})
            text = f"{type(error).__name__}: {error}"
            return Attempt(None, clipped(self.redactor.redact_text(text)))

    async def run_polling(
        self,
        oracle: OracleMaterial,
        params: Mapping[str, JsonValue],
        satisfied: Callable[[OracleExecution], bool] | None,
        retry_for_seconds: float,
    ) -> LocalOracleOutcome:
        deadline = time.monotonic() + retry_for_seconds
        while True:
            attempt = await self.attempt(oracle, params)
            execution = attempt.execution
            if execution is None or satisfied is None or satisfied(execution):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(POLL_INTERVAL_SECONDS, remaining))
        if execution is None:
            return LocalOracleOutcome(uuid4(), OracleResultStatus.error, [], False, attempt.error)
        return LocalOracleOutcome(
            uuid4(), OracleResultStatus.ok, execution.rows, execution.rows_truncated, None
        )

    async def gold_points_of(
        self,
        oracle: OracleMaterial,
        params: Mapping[str, JsonValue],
        outcome: LocalOracleOutcome,
    ) -> list[GoldPoint]:
        points = await asyncio.to_thread(
            evaluate_gold_points,
            oracle.gold_points,
            outcome.rows,
            self.resolved_params(oracle, params),
            outcome.result_id,
        )
        return [
            point.model_copy(
                update={
                    "value": self.redactor.redact_json(point.value),
                    "rendered": self.redactor.redact_text(point.rendered),
                }
            )
            for point in points
        ]


class LocalStepChecks:
    """Resolves gold points and checks database expectations; the twin of `StepChecks`."""

    def __init__(self, oracles: LocalOracles, clock_at: datetime, zone: tzinfo) -> None:
        self.oracles = oracles
        self.clock_at = clock_at
        self.zone = zone

    def with_sources(
        self, oracle: OracleMaterial, role: str, given: Mapping[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return fill_parameter_sources(oracle.params_schema, given, self.clock_at, self.zone, role)

    def unknown_oracle(self, name: str) -> Verdict | None:
        return None if self.oracles.find(name) is not None else oracle_not_found_verdict(name)

    async def resolve_gold(self, role: str, gold_from: GoldFrom) -> GoldResolution:
        name = gold_from.oracle
        oracle = self.oracles.find(name)
        if oracle is None:
            return GoldResolution([], oracle_not_found_verdict(name))
        try:
            params = self.with_sources(oracle, role, gold_from.params)
        except ParameterSourceError as error:
            return GoldResolution([], params_invalid_verdict(name, str(error)))
        outcome = await self.oracles.run_polling(oracle, params, None, 0.0)
        standing = OracleStanding(name, OracleApproval.approved, outcome.status, outcome.error)
        blocked = oracle_gate_verdict(standing)
        if blocked is None and outcome.rows_truncated:
            blocked = oracle_truncated_verdict(name)
        if blocked is not None:
            return GoldResolution([], blocked)
        try:
            points = await self.oracles.gold_points_of(oracle, params, outcome)
        except (OracleExecutionError, RenderError) as error:
            return GoldResolution(
                [],
                uncertain_verdict(
                    ORACLE_ERROR, f"oracle {name}: gold points failed: {error.message}"
                ),
            )
        return GoldResolution(points)

    async def check_db(
        self, role: str, expect_db: ExpectDb, gold: Mapping[str, GoldPoint]
    ) -> DbCheckOutcome:
        name = expect_db.oracle
        oracle = self.oracles.find(name)
        if oracle is None:
            return blocked_check_outcome(
                OracleStanding(name, None, None), oracle_not_found_verdict(name)
            )
        pending = OracleStanding(name, OracleApproval.approved, OracleResultStatus.ok)
        try:
            expect = interpolated_expectation(expect_db.expect, gold)
        except (UnknownGoldKeyError, ValidationError) as error:
            return blocked_check_outcome(
                pending, gold_unavailable_verdict(str(error)[:GOLD_ERROR_LIMIT])
            )
        try:
            params = self.with_sources(oracle, role, expect_db.params)
        except ParameterSourceError as error:
            return blocked_check_outcome(pending, params_invalid_verdict(name, str(error)))
        outcome = await self.oracles.run_polling(
            oracle,
            params,
            lambda execution: expectation_holds(expect, execution.rows, execution.rows_truncated),
            float(expect_db.retry_for_seconds),
        )
        standing = OracleStanding(name, OracleApproval.approved, outcome.status, outcome.error)
        gate = oracle_gate_verdict(standing)
        if gate is not None:
            return blocked_check_outcome(standing, gate, outcome.result_id)
        checks = evaluate_db_expectation(
            expect, outcome.rows, outcome.rows_truncated, outcome.result_id
        )
        return DbCheckOutcome(checks, db_checks_verdict(standing, checks))


class LocalTruthHooks:
    """The `StepHooks` of a local run; the twin of `TruthStepHooks`.

    The gold points of the steps already run are kept in memory, per scenario run and attempt,
    where the platform reads them back from the step rows.
    """

    def __init__(self, checks: LocalStepChecks) -> None:
        self.checks = checks
        self._gold: dict[tuple[UUID, int], dict[int, list[GoldPoint]]] = {}

    def forget(self) -> None:
        self._gold.clear()

    def attempt_gold(
        self, run_scenario_id: UUID, attempt: int, before_index: int
    ) -> dict[str, GoldPoint]:
        recorded = self._gold.get((run_scenario_id, attempt), {})
        return gold_mapping(
            point for index in sorted(recorded) if index < before_index for point in recorded[index]
        )

    def remember(self, context: StepContext, points: list[GoldPoint]) -> None:
        key = (context.run_scenario_id, context.attempt)
        self._gold.setdefault(key, {})[context.index] = points

    async def before_step(self, context: StepContext) -> PreparedStep:
        step = context.step
        if context.index == 0:
            self._gold.pop((context.run_scenario_id, context.attempt), None)
        if not needs_truth_checks(step):
            return PreparedStep(step=step)
        gold: dict[str, GoldPoint] = {}
        if gold_references(step):
            gold = self.attempt_gold(context.run_scenario_id, context.attempt, context.index)
        columns: dict[str, JsonValue] = {}
        if step.gold_from is not None:
            resolution = await self.checks.resolve_gold(context.scenario.role, step.gold_from)
            if resolution.blocked is not None:
                return PreparedStep(step=step, halt=resolution.blocked)
            gold.update(gold_mapping(resolution.gold_points))
            self.remember(context, resolution.gold_points)
            stored_points: list[JsonValue] = [
                point.model_dump(mode="json") for point in resolution.gold_points
            ]
            columns[GOLD_POINTS_COLUMN] = stored_points
        if step.expect_db is not None:
            blocked = self.checks.unknown_oracle(step.expect_db.oracle)
            if blocked is not None:
                return PreparedStep(step=step, halt=blocked)
        try:
            interpolated = interpolate_step(step, gold).step
            if step.expect_db is not None:
                interpolated_expectation(step.expect_db.expect, gold)
        except (UnknownGoldKeyError, ValidationError) as error:
            reason = str(error)[:GOLD_ERROR_LIMIT]
            return PreparedStep(step=step, halt=gold_unavailable_verdict(reason))
        return PreparedStep(step=interpolated, step_columns=columns)

    async def after_step(
        self, context: StepContext, step_id: UUID, record: StepRecord, tier0: Tier0Result
    ) -> StepAssessment:
        step = context.step
        if not needs_truth_checks(step):
            return StepAssessment()
        gold = self.attempt_gold(context.run_scenario_id, context.attempt, context.index + 1)
        failures: tuple[Tier0Failure, ...] = ()
        if gold_references(step):
            try:
                texts = interpolate_step(step, gold).gold_answer_texts
            except (UnknownGoldKeyError, ValidationError) as error:
                reason = str(error)[:GOLD_ERROR_LIMIT]
                return self.assessment(gold_unavailable_verdict(reason), (), [])
            failures = tuple(gold_text_failures(record.answer, texts))
        verdict: Verdict | None = None
        db_checks: list[DbCheck] = []
        if step.expect_db is not None and record.ok is not False:
            outcome = await self.checks.check_db(context.scenario.role, step.expect_db, gold)
            verdict = outcome.verdict
            db_checks = outcome.db_checks
        return self.assessment(verdict, failures, db_checks)

    def assessment(
        self,
        verdict: Verdict | None,
        failures: tuple[Tier0Failure, ...],
        db_checks: list[DbCheck],
    ) -> StepAssessment:
        columns: dict[str, JsonValue] = {}
        if db_checks:
            stored_checks: list[JsonValue] = [check.model_dump(mode="json") for check in db_checks]
            columns[DB_CHECKS_COLUMN] = stored_checks
        if verdict is not None and verdict.status is not VerdictStatus.pass_:
            columns.update(decided_columns(verdict))
        return StepAssessment(verdict=verdict, failures=failures, step_columns=columns)


class LocalTruth:
    """Seeds and oracles of a local run.

    `hooks` is what the step loop calls around every step. `reset_seed` runs the reset script of
    `seeds` in the manifest and then its hash command, like the platform's seed gate does before a
    run that asks for a reset. Nothing here needs Postgres, Temporal or an approval step.
    """

    def __init__(
        self,
        bundle: LocalBundle,
        environment: ResolvedEnvironment,
        settings: LocalEngineSettings | None = None,
        clock_at: datetime | None = None,
    ) -> None:
        engine = settings if settings is not None else LocalEngineSettings()
        manifest = bundle.manifest
        self.bundle = bundle
        self.environment = environment
        self.redactor = environment.new_redactor()
        self.oracles = LocalOracles(
            manifest,
            environment,
            {material.name: material for material in oracle_materials(manifest, bundle.files)},
            OracleLimits(engine.oracle_statement_timeout_ms, engine.oracle_max_rows),
        )
        self._hooks = LocalTruthHooks(
            LocalStepChecks(
                self.oracles,
                clock_at if clock_at is not None else utc_now(),
                manifest_timezone(manifest),
            )
        )
        self.hooks: StepHooks = self._hooks
        self._seed_runner = SeedRunner(engine.seed_script_timeout_seconds)
        self._hash_runner = HashCommandRunner(engine.seed_script_timeout_seconds)

    @property
    def has_seed(self) -> bool:
        seeds = self.bundle.manifest.seeds
        return seeds is not None and seeds.reset_script is not None

    def refused(self, message: str) -> SeedOutcome:
        return SeedOutcome(ok=False, hash=None, message=self.redactor.redact_text(message))

    async def reset_seed(self) -> SeedOutcome:
        manifest = self.bundle.manifest
        seeds = manifest.seeds
        if seeds is None or seeds.reset_script is None:
            return self.refused("the bundle declares no seeds.reset_script")
        if seeds.reset_script not in self.bundle.files:
            return self.refused(f"the reset script {seeds.reset_script} is not in the bundle")
        material = SeedFiles(
            reset_script_path=seeds.reset_script,
            hash_command=seeds.hash_command,
            dsn_env=seeds.dsn_env,
            files={
                path: content
                for path, content in self.bundle.files.items()
                if path.startswith(SEEDS_FOLDER)
            },
        )
        environment = seed_environment(
            self.environment, [variable.name for variable in manifest.environment]
        )
        observed: str | None = None
        try:
            reset = await self._seed_runner.reset(material, environment)
            if reset.exit_code != SUCCESS_EXIT_CODE:
                return self.refused(
                    f"the reset script exited with code {reset.exit_code}: {reset.output_excerpt}"
                )
            if seeds.hash_command is not None:
                observed = await self._hash_runner.run(material, environment)
        except SeedFailure as failure:
            return self.refused(f"{failure.code.value}: {failure.message}")
        return self.settle(seeds.expected_hash, observed)

    def settle(self, expected: str | None, observed: str | None) -> SeedOutcome:
        if observed is None:
            return SeedOutcome(
                ok=True,
                hash=None,
                message="the seed was reset; with no hash command its state was not verified",
            )
        if expected is not None and observed != expected:
            return SeedOutcome(
                ok=False,
                hash=observed,
                message=(
                    "seed mismatch: the data differs from the seed "
                    f"(observed {observed}, expected {expected})"
                ),
            )
        verified = "matches the expected hash" if expected is not None else "is the first hash seen"
        return SeedOutcome(
            ok=True, hash=observed, message=f"the seed was reset and its hash {verified}"
        )

    async def close(self) -> None:
        self._hooks.forget()
