from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo
from uuid import UUID

from pydantic import JsonValue, ValidationError

from tessa_api.db.models import BundleRow, OracleTemplateRow, RunRow
from tessa_api.db.session import SessionFactory
from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.enums import OracleApproval, OracleResultStatus
from tessa_api.schemas.runs import RunConfigSnapshot
from tessa_api.services.oracle_params import ParameterSourceError, fill_parameter_sources
from tessa_worker.invariants.oracle import OracleRun, failed_run
from tessa_worker.truth.clock import manifest_timezone, utc_now
from tessa_worker.truth.oracle_service import OracleService, redactor_for

NO_DETAIL = "no detail"


@dataclass(frozen=True, slots=True)
class OracleScope:
    run_id: UUID
    bundle_id: UUID
    clock: datetime
    zone: tzinfo


def run_clock(run: RunRow) -> datetime:
    try:
        snapshot = RunConfigSnapshot.model_validate(run.config_snapshot).clock
    except ValidationError:
        snapshot = None
    return utc_now() if snapshot is None else snapshot.at


def scope_of(run: RunRow, bundle: BundleRow, manifest: BundleManifest) -> OracleScope:
    return OracleScope(
        run_id=run.id, bundle_id=bundle.id, clock=run_clock(run), zone=manifest_timezone(manifest)
    )


class ServiceOracleRunner:
    def __init__(
        self, oracles: OracleService, session_factory: SessionFactory, scope: OracleScope
    ) -> None:
        self.oracles = oracles
        self.session_factory = session_factory
        self.scope = scope
        self.templates: dict[str, OracleTemplateRow | None] = {}

    async def template(self, name: str) -> OracleTemplateRow | None:
        if name not in self.templates:
            async with self.session_factory() as session:
                self.templates[name] = await self.oracles.find_template(
                    session, self.scope.bundle_id, name
                )
        return self.templates[name]

    async def approval_of(self, name: str) -> OracleApproval | None:
        template = await self.template(name)
        return None if template is None else template.approval

    async def run(self, name: str, params: Mapping[str, JsonValue]) -> OracleRun:
        template = await self.template(name)
        if template is None:
            return failed_run(f"oracle {name} is not an oracle of the bundle")
        try:
            filled = fill_parameter_sources(
                template.params_schema, params, self.scope.clock, self.scope.zone, None
            )
        except ParameterSourceError as error:
            return failed_run(f"parameters: {error}")
        outcome = await self.oracles.run_fresh(template, filled, self.scope.run_id)
        if outcome.status is not OracleResultStatus.ok:
            return failed_run(outcome.error or NO_DETAIL)
        if not outcome.rows:
            return OracleRun(row_count=0, rows=[], rows_truncated=False, error=None)
        subject = await self.oracles.load_subject(template, self.scope.run_id)
        redactor = redactor_for(subject)
        return OracleRun(
            row_count=len(outcome.rows),
            rows=[redactor.redact_object(row) for row in outcome.rows],
            rows_truncated=outcome.rows_truncated,
            error=None,
        )
