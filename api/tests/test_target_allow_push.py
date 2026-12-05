import httpx
import pytest
from fastapi import FastAPI

from tessa_api.schemas.enums import UserRole
from tests.stage_one import TARGETS_PATH
from tests.streams.run_rows import World, create_world
from tests.support import AuthHeaders, MakeUser

pytestmark = pytest.mark.integration


@pytest.fixture
async def member_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def admin_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.admin))


@pytest.fixture
async def world(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
) -> World:
    member = await make_user(UserRole.member)
    return await create_world(db_app, client, member, auth_headers(member))


async def test_a_target_does_not_allow_push_until_an_admin_says_so(
    client: httpx.AsyncClient, member_headers: dict[str, str], world: World
) -> None:
    response = await client.get(f"{TARGETS_PATH}/{world.target_id}", headers=member_headers)
    assert response.status_code == 200, response.text
    assert response.json()["allow_push"] is False


async def test_only_an_admin_turns_allow_push_on(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    admin_headers: dict[str, str],
    world: World,
) -> None:
    path = f"{TARGETS_PATH}/{world.target_id}"
    refused = await client.patch(path, json={"allow_push": True}, headers=member_headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "role_required"

    allowed = await client.patch(path, json={"allow_push": True}, headers=admin_headers)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["allow_push"] is True

    turned_off = await client.patch(path, json={"allow_push": False}, headers=member_headers)
    assert turned_off.status_code == 403, turned_off.text
    read = await client.get(path, headers=member_headers)
    assert read.json()["allow_push"] is True


async def test_a_member_can_send_the_value_it_already_has(
    client: httpx.AsyncClient, member_headers: dict[str, str], world: World
) -> None:
    response = await client.patch(
        f"{TARGETS_PATH}/{world.target_id}",
        json={"allow_push": False, "name": "Renamed"},
        headers=member_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["allow_push"] is False


async def test_allow_push_cannot_be_null(
    client: httpx.AsyncClient, admin_headers: dict[str, str], world: World
) -> None:
    response = await client.patch(
        f"{TARGETS_PATH}/{world.target_id}", json={"allow_push": None}, headers=admin_headers
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"][0]["loc"] == ["body", "allow_push"]
