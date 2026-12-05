from collections.abc import Mapping

from tessa_api.schemas.cases import MAX_CASE_FILE_BYTES, CasesSpec
from tessa_api.schemas.enums import OracleApproval
from tessa_api.services.oracle_params import ParameterSourceError
from tessa_worker.cli.local_truth import LocalStepChecks
from tessa_worker.engine.cases import (
    CaseRows,
    oracle_case_rows,
    rows_from_csv,
    unavailable_rows,
)
from tessa_worker.engine.contracts import AttemptSpec
from tessa_worker.truth.truth_verdicts import (
    OracleStanding,
    oracle_not_found_verdict,
    params_invalid_verdict,
)


class LocalCaseRows:
    """Reads the rows of a table of cases from the bundle in memory or from one of its oracles."""

    def __init__(self, files: Mapping[str, bytes], checks: LocalStepChecks) -> None:
        self.files = files
        self.checks = checks

    async def load(self, spec: AttemptSpec, cases: CasesSpec) -> CaseRows:
        source = cases.source
        if source.seed_file is not None:
            return self.from_file(source.seed_file, cases.max)
        if source.oracle is not None:
            return await self.from_oracle(spec, source.oracle, cases.max)
        return unavailable_rows("the cases name no source")

    def from_file(self, path: str, limit: int) -> CaseRows:
        content = self.files.get(path)
        if content is None:
            return unavailable_rows(f"{path} is not a file of the bundle")
        if len(content) > MAX_CASE_FILE_BYTES:
            return unavailable_rows(f"{path} is larger than {MAX_CASE_FILE_BYTES} bytes")
        return rows_from_csv(content.decode("utf-8-sig", errors="replace"), path, limit)

    async def from_oracle(self, spec: AttemptSpec, name: str, limit: int) -> CaseRows:
        oracle = self.checks.oracles.find(name)
        if oracle is None:
            return CaseRows(blocked=oracle_not_found_verdict(name))
        try:
            params = self.checks.with_sources(oracle, spec.role, {})
        except ParameterSourceError as error:
            return CaseRows(blocked=params_invalid_verdict(name, str(error)))
        outcome = await self.checks.oracles.run_polling(oracle, params, None, 0.0)
        standing = OracleStanding(name, OracleApproval.approved, outcome.status, outcome.error)
        return oracle_case_rows(name, standing, outcome.rows, outcome.rows_truncated, limit)
