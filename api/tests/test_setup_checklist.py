import httpx
import pytest
from fastapi import FastAPI

from tessa_api.schemas.enums import UserRole
from tests.stage_one import TARGETS_PATH, create_target
from tests.support import AuthHeaders, MakeUser

pytestmark = pytest.mark.integration


async def test_a_new_target_has_nothing_done_and_nothing_in_flight(
    db_app: FastAPI, client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    headers = auth_headers(await make_user(UserRole.member))
    target = await create_target(client, headers)

    reply = await client.get(f"{TARGETS_PATH}/{target['id']}/setup", headers=headers)

    assert reply.status_code == 200
    body = reply.json()
    assert body["complete"] is False
    assert [(item["id"], item["done"]) for item in body["items"]] == [
        ("bundle", False),
        ("environment", False),
        ("health", False),
        ("run", False),
    ]
    assert all(item["next_step"] for item in body["items"])
    assert [(item["id"], item["count"]) for item in body["in_flight"]] == [
        ("findings_in_fix", 0),
        ("scenarios_to_review", 0),
        ("proposal_items", 0),
    ]


async def test_an_unknown_target_has_no_checklist(
    db_app: FastAPI, client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    headers = auth_headers(await make_user(UserRole.viewer))
    reply = await client.get(
        f"{TARGETS_PATH}/00000000-0000-4000-8000-000000000000/setup", headers=headers
    )
    assert reply.status_code == 404
