from uuid import UUID

from tessa_api.db.models import BundleRow
from tessa_api.db.session import SessionFactory
from tessa_api.schemas.cases import MAX_CASE_FILE_BYTES, CasesSpec
from tessa_api.schemas.enums import OracleResultStatus
from tessa_api.services.oracle_params import ParameterSourceError
from tessa_api.services.storage import BundleStore, sha256_hex
from tessa_worker.engine.cases import (
    CaseRows,
    oracle_case_rows,
    rows_from_csv,
    unavailable_rows,
)
from tessa_worker.engine.contracts import AttemptSpec
from tessa_worker.truth.step_checks import StepChecks
from tessa_worker.truth.truth_verdicts import (
    OracleStanding,
    oracle_gate_verdict,
    oracle_not_found_verdict,
    params_invalid_verdict,
)


class PlatformCaseRows:
    """Reads the rows of a table of cases from the stored bundle or from an approved oracle."""

    def __init__(
        self, session_factory: SessionFactory, bundles: BundleStore, checks: StepChecks
    ) -> None:
        self.session_factory = session_factory
        self.bundles = bundles
        self.checks = checks

    async def load(self, spec: AttemptSpec, cases: CasesSpec) -> CaseRows:
        source = cases.source
        if source.seed_file is not None:
            return await self.from_file(spec.bundle_id, source.seed_file, cases.max)
        if source.oracle is not None:
            return await self.from_oracle(spec, source.oracle, cases.max)
        return unavailable_rows("the cases name no source")

    async def from_file(self, bundle_id: UUID, path: str, limit: int) -> CaseRows:
        async with self.session_factory() as session:
            bundle = await session.get(BundleRow, bundle_id)
        if bundle is None or bundle.storage_path is None:
            return unavailable_rows("the bundle of the run has no stored files")
        entry = next((item for item in bundle.files if item.get("path") == path), None)
        if entry is None:
            return unavailable_rows(f"{path} is not a file of the bundle of the run")
        size = int(entry["size_bytes"])
        if size > MAX_CASE_FILE_BYTES:
            return unavailable_rows(f"{path} is larger than {MAX_CASE_FILE_BYTES} bytes")
        content = await self.bundles.read(bundle.storage_path, path, size + 1)
        if content is None or sha256_hex(content) != entry["sha256"]:
            return unavailable_rows(
                f"{path} is missing from the bundle store or differs from the accepted bundle"
            )
        return rows_from_csv(content.decode("utf-8-sig", errors="replace"), path, limit)

    async def from_oracle(self, spec: AttemptSpec, name: str, limit: int) -> CaseRows:
        scope = await self.checks.load_scope(spec.run_id, spec.run_scenario_id)
        template = await self.checks.template_for(scope, name)
        if template is None:
            return CaseRows(blocked=oracle_not_found_verdict(name))
        before = oracle_gate_verdict(OracleStanding(name, template.approval, OracleResultStatus.ok))
        if before is not None:
            return CaseRows(blocked=before)
        try:
            params = self.checks.with_sources(scope, template, {})
        except ParameterSourceError as error:
            return CaseRows(blocked=params_invalid_verdict(name, str(error)))
        outcome = await self.checks.oracles.run_fresh(template, params, scope.run_id)
        standing = OracleStanding(name, template.approval, outcome.status, outcome.error)
        return oracle_case_rows(name, standing, outcome.rows, outcome.rows_truncated, limit)
