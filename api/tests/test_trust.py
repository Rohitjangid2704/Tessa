import httpx
import pytest
from fastapi import FastAPI

from tessa_api.schemas.enums import UserRole
from tessa_api.schemas.reports import RunReport
from tests.support import AuthHeaders, MakeUser


@pytest.mark.integration
async def test_the_trust_block_is_empty_before_the_first_run(
    db_app: FastAPI, client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    headers = auth_headers(await make_user(UserRole.viewer))

    reply = await client.get("/api/v1/trust", headers=headers)

    assert reply.status_code == 200
    body = reply.json()
    assert body["suite_power"] is None
    assert body["mutation_measured_at"] is None
    assert body["judge_agreement"] is None
    assert body["judge_labels"] == 0
    assert body["verdicts_by_tier"] == {"code": 0, "laya": 0, "judge": 0, "human": 0}
    assert body["uncertain"] == 0


@pytest.mark.integration
async def test_an_unknown_run_has_no_trust_block(
    db_app: FastAPI, client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    headers = auth_headers(await make_user(UserRole.viewer))
    reply = await client.get(
        "/api/v1/trust", params={"run_id": "00000000-0000-4000-8000-000000000000"}, headers=headers
    )
    assert reply.status_code == 404


def test_the_run_report_schema_carries_the_trust_block() -> None:
    schema = RunReport.model_json_schema(by_alias=True)
    assert "trust" in schema["required"]
    assert set(schema["$defs"]["TrustBlock"]["properties"]) == {
        "suite_power",
        "mutants",
        "mutation_measured_at",
        "judge_agreement",
        "judge_labels",
        "verdicts_by_tier",
        "uncertain",
        "pass_hat_k",
        "flaky_rate",
    }
