import asyncio
import logging
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tessa_api.schemas.common import Verdict, Viewport
from tessa_api.schemas.enums import AdapterKind, RunScenarioStatus, VerdictStatus
from tessa_api.schemas.steps import Tier0Failure
from tessa_api.schemas.temporal import AttemptResult
from tessa_api.services.scenario_variables import with_run_marker
from tessa_worker.activities.drive_ports import (
    AdapterOpenError,
    AdapterOpenRequest,
    LiveSessionAdapter,
    OpenedAdapter,
    StepContext,
)
from tessa_worker.adapters.base import ProducedArtifact
from tessa_worker.adapters.errors import StepRefusedError
from tessa_worker.engine.contracts import AttemptProgress, AttemptSpec, EngineParts
from tessa_worker.verdicts import (
    ATTEMPT_ERRORED,
    SCENARIO_TIMEOUT,
    STEP_NOT_COMPLETED,
    TIER0_FAILED,
    fail_verdict,
    pass_verdict,
    skipped_verdict,
    uncertain_verdict,
)

logger = logging.getLogger("tessa_worker.drive")

DEFAULT_VIEWPORT = Viewport(width=1280, height=720)
ADAPTER_CLOSE_TIMEOUT_SECONDS = 30.0
ERROR_TEXT_LIMIT = 300


@dataclass(frozen=True, slots=True)
class StepFinding:
    index: int
    label: str
    ok: bool | None
    error: str | None
    failures: tuple[Tier0Failure, ...]
    hook_verdict: Verdict | None


def compose_attempt_verdict(findings: Sequence[StepFinding]) -> Verdict:
    for finding in findings:
        if finding.hook_verdict is not None and finding.hook_verdict.status is VerdictStatus.fail:
            return finding.hook_verdict
        if finding.ok is False:
            detail = finding.error or "no detail was reported"
            return fail_verdict(
                f"step {finding.index + 1} ({finding.label}) did not complete: {detail}",
                STEP_NOT_COMPLETED,
            )
        if finding.failures:
            first = finding.failures[0]
            return fail_verdict(
                f"step {finding.index + 1} ({finding.label}): {first.check.value}: {first.message}",
                TIER0_FAILED,
            )
    for finding in findings:
        if (
            finding.hook_verdict is not None
            and finding.hook_verdict.status is not VerdictStatus.pass_
        ):
            return finding.hook_verdict
    return pass_verdict()


def redacted(text: str, opened: OpenedAdapter | None) -> str:
    shortened = text[:ERROR_TEXT_LIMIT]
    return shortened if opened is None else opened.redact(shortened)


def failure_fields(error: BaseException, opened: OpenedAdapter | None) -> dict[str, str]:
    frames = traceback.extract_tb(error.__traceback__)
    origin = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    return {
        "error_type": type(error).__name__,
        "error": redacted(str(error), opened),
        "origin": origin,
    }


async def drive_attempt(
    spec: AttemptSpec, parts: EngineParts, progress: AttemptProgress
) -> AttemptResult:
    return await AttemptDriver(spec, parts, progress).execute()


class AttemptDriver:
    def __init__(self, spec: AttemptSpec, parts: EngineParts, progress: AttemptProgress) -> None:
        self.spec = spec
        self.parts = parts
        self.progress = progress
        self.opened: OpenedAdapter | None = None

    async def execute(self) -> AttemptResult:
        try:
            return await self.run_within_timeout()
        except AdapterOpenError as error:
            logger.warning(
                "drive_adapter_not_opened",
                extra={
                    "run_scenario_id": str(self.spec.run_scenario_id),
                    "reason": str(error),
                },
            )
            if error.skip_reason is not None:
                return self.halted(skipped_verdict(error.skip_reason, str(error)))
            return self.errored(str(error))
        except Exception as error:
            logger.error(
                "drive_attempt_failed",
                extra={
                    "run_scenario_id": str(self.spec.run_scenario_id),
                    "attempt": self.spec.attempt,
                    **failure_fields(error, self.opened),
                },
            )
            return self.errored(f"{type(error).__name__}: {error}")
        finally:
            await self.release()

    async def run_within_timeout(self) -> AttemptResult:
        limit = asyncio.timeout(self.spec.timeout_seconds)
        try:
            async with limit:
                return await self.run_steps()
        except TimeoutError:
            if not limit.expired():
                raise
            return self.finished(
                fail_verdict(
                    f"the scenario exceeded its timeout of {self.spec.timeout_seconds} seconds",
                    SCENARIO_TIMEOUT,
                )
            )

    async def run_steps(self) -> AttemptResult:
        spec = self.spec
        sink = self.parts.sink
        opened = await self.parts.adapters.open(
            AdapterOpenRequest(
                target_id=spec.target_id,
                bundle_id=spec.bundle_id,
                role=spec.role,
                interface_id=spec.interface_id,
                run_id=spec.run_id,
                run_scenario_id=spec.run_scenario_id,
                attempt=spec.attempt,
                read_only=spec.read_only,
                step_timeout_seconds=float(spec.timeout_seconds),
                browser_session_id=spec.browser_session_id,
            )
        )
        self.opened = opened
        if opened.adapter.kind is AdapterKind.browser:
            await sink.start_session(opened, spec.scenario_title)
        findings: list[StepFinding] = []
        for index, step in enumerate(spec.scenario.steps):
            self.progress.step_index = index
            context = StepContext(
                run_id=spec.run_id,
                run_scenario_id=spec.run_scenario_id,
                attempt=spec.attempt,
                index=index,
                read_only=spec.read_only,
                scenario=spec.scenario,
                step=with_run_marker(step, spec.run_id),
            )
            prepared = await self.parts.hooks.before_step(context)
            if prepared.halt is not None:
                return self.halted(prepared.halt)
            try:
                record = await opened.adapter.drive(prepared.step)
            except StepRefusedError as refusal:
                reason = redacted(str(refusal), opened)
                return self.halted(skipped_verdict(refusal.skip_reason, reason))
            tier0 = self.parts.tier0(record, prepared.step.expect, opened.tier0_context)
            recorded = await sink.record_step(index, record, tier0, prepared.step_columns)
            self.progress.steps_recorded += 1
            assessment = await self.parts.hooks.after_step(context, recorded.step_id, record, tier0)
            merged = await sink.apply_assessment(recorded, tier0, assessment)
            await sink.announce_step(recorded, record, len(merged.failures))
            findings.append(
                StepFinding(
                    index=index,
                    label=record.label,
                    ok=record.ok,
                    error=record.error,
                    failures=tuple(merged.failures),
                    hook_verdict=assessment.verdict,
                )
            )
            if record.ok is False:
                break
        return self.finished(compose_attempt_verdict(findings))

    async def release(self) -> None:
        opened = self.opened
        if opened is None:
            return
        sink = self.parts.sink
        produced: Sequence[ProducedArtifact] = ()
        try:
            async with asyncio.timeout(ADAPTER_CLOSE_TIMEOUT_SECONDS):
                await opened.adapter.close()
                if sink.session_started and isinstance(opened.adapter, LiveSessionAdapter):
                    produced = await opened.adapter.session_artifacts()
        except Exception as error:
            logger.error(
                "drive_adapter_close_failed",
                extra={
                    "run_scenario_id": str(self.spec.run_scenario_id),
                    **failure_fields(error, opened),
                },
            )
        if sink.session_started:
            try:
                await sink.end_session(produced)
            except Exception as error:
                logger.error(
                    "drive_session_end_failed",
                    extra={
                        "browser_session_id": str(self.spec.browser_session_id),
                        **failure_fields(error, opened),
                    },
                )

    def finished(self, verdict: Verdict) -> AttemptResult:
        sink = self.parts.sink
        return AttemptResult(
            status=RunScenarioStatus.finished,
            steps_recorded=self.progress.steps_recorded,
            cost_usd=sink.cost_usd,
            browser_session_id=self.spec.browser_session_id if sink.session_started else None,
            verdict=verdict,
            error=None,
        )

    def halted(self, verdict: Verdict) -> AttemptResult:
        result = self.finished(verdict)
        if verdict.status is VerdictStatus.skipped:
            return result.model_copy(update={"status": RunScenarioStatus.skipped})
        return result

    def errored(self, reason: str) -> AttemptResult:
        sink = self.parts.sink
        text = redacted(reason, self.opened)
        return AttemptResult(
            status=RunScenarioStatus.errored,
            steps_recorded=self.progress.steps_recorded,
            cost_usd=sink.cost_usd,
            browser_session_id=self.spec.browser_session_id if sink.session_started else None,
            verdict=uncertain_verdict(ATTEMPT_ERRORED, text),
            error=text,
        )
