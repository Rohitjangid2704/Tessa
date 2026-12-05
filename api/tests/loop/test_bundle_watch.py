import uuid
from typing import Any

import httpx
import pytest

from tessa_api.schemas.enums import UserRole
from tessa_api.services.bundle_watch import DEFAULT_WATCH_GLOBS
from tests.bundle_fixtures import gracie_like, mutate_manifest
from tests.bundles.support import upload_zip
from tests.stage_one import create_target
from tests.stage_two.support import SeededTarget
from tests.support import AuthHeaders, MakeUser
from tests.zip_builder import build_zip

pytestmark = pytest.mark.integration

COMMIT = "3f2a9c1d4e5b6a7c8d9e0f1a2b3c4d5e6f7a8b9c"


def watch_path(target_id: str) -> str:
    return f"/api/v1/targets/{target_id}/bundle/watch"


def with_source(document: dict[str, Any]) -> None:
    document["source"] = {"commit": COMMIT, "branch": "feature/rooms", "dirty": True}


@pytest.fixture
async def viewer_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.viewer))


async def test_a_bundle_without_a_source_section_has_no_commit_and_gets_the_defaults(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    response = await client.get(watch_path(seeded.target_id), headers=member_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target_id"] == seeded.target_id
    assert body["bundle_id"] == seeded.bundle_id
    assert body["bundle_version"] == 1
    assert body["source_commit"] is None
    assert body["source_branch"] is None
    assert body["source_dirty"] is None
    assert body["watch_globs"] == list(DEFAULT_WATCH_GLOBS)
    assert body["manifest_globs"] == []


async def test_the_commit_comes_from_the_latest_valid_bundle(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    files = mutate_manifest(gracie_like(seeded.token), with_source)
    uploaded = await upload_zip(client, member_headers, build_zip(files, prefix="tessa/"))
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["bundle"]["validation_status"] == "valid"
    response = await client.get(watch_path(seeded.target_id), headers=member_headers)
    body = response.json()
    assert body["bundle_id"] == uploaded.json()["bundle"]["id"]
    assert body["bundle_version"] == 2
    assert body["source_commit"] == COMMIT
    assert body["source_branch"] == "feature/rooms"
    assert body["source_dirty"] is True


async def test_a_viewer_may_read_it(
    client: httpx.AsyncClient, viewer_headers: dict[str, str], seeded: SeededTarget
) -> None:
    response = await client.get(watch_path(seeded.target_id), headers=viewer_headers)
    assert response.status_code == 200, response.text


async def test_it_needs_a_token(client: httpx.AsyncClient, seeded: SeededTarget) -> None:
    response = await client.get(watch_path(seeded.target_id))
    assert response.status_code == 401


async def test_an_unknown_target_is_not_found(
    client: httpx.AsyncClient, member_headers: dict[str, str]
) -> None:
    response = await client.get(watch_path(str(uuid.uuid4())), headers=member_headers)
    assert response.status_code == 404


async def test_a_target_without_a_bundle_answers_the_defaults_and_no_bundle(
    client: httpx.AsyncClient, member_headers: dict[str, str]
) -> None:
    target = await create_target(client, member_headers, name="Empty")
    response = await client.get(watch_path(str(target["id"])), headers=member_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["bundle_id"] is None
    assert body["bundle_version"] is None
    assert body["source_commit"] is None
    assert body["watch_globs"] == list(DEFAULT_WATCH_GLOBS)


async def test_an_unknown_query_parameter_is_refused(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    response = await client.get(
        watch_path(seeded.target_id), params={"since": "abc"}, headers=member_headers
    )
    assert response.status_code == 422
