import io
import zipfile

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.main import create_app
from tessa_api.schemas.enums import UserRole
from tessa_api.services.demo import SCENARIO_KEYS, zip_bundle
from tests.support import API_ROOT, AuthHeaders, MakeUser, settings_with

DEMO_BUNDLE = API_ROOT.parent / "demo" / "bundle" / "tessa"
TOKEN = "tgt_abcdefghijklmnopqrstuv"


def test_the_demo_bundle_is_zipped_under_tessa_with_the_target_token() -> None:
    archive = zipfile.ZipFile(io.BytesIO(zip_bundle(DEMO_BUNDLE, TOKEN)))
    names = archive.namelist()
    assert "tessa/manifest.yaml" in names
    assert all(name.startswith("tessa/") for name in names)
    manifest = archive.read("tessa/manifest.yaml").decode()
    assert f"target_token: {TOKEN}" in manifest
    assert manifest.count("target_token:") == 1


def test_the_demo_bundle_carries_every_scenario_the_walk_looks_for() -> None:
    scenario_text = "\n".join(
        path.read_text(encoding="utf-8") for path in (DEMO_BUNDLE / "scenarios").rglob("*.yaml")
    )
    for key in SCENARIO_KEYS:
        assert f"id: {key}\n" in scenario_text


@pytest.mark.integration
async def test_the_demo_is_unavailable_without_a_demo_app(
    client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    member = auth_headers(await make_user(UserRole.member))
    state = await client.get("/api/v1/demo", headers=member)
    assert state.status_code == 200
    assert state.json()["available"] is False
    assert state.json()["state"] == "idle"
    refused = await client.post("/api/v1/demo", headers=member)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "demo_unavailable"


@pytest.mark.integration
async def test_a_viewer_can_read_the_demo_but_not_start_it(
    database: None, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    settings = settings_with(demo_url="http://demo.invalid:8600", demo_bundle_dir=DEMO_BUNDLE)
    application: FastAPI = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            viewer = auth_headers(await make_user(UserRole.viewer))
            state = await client.get("/api/v1/demo", headers=viewer)
            assert state.json()["available"] is True
            assert [step["status"] for step in state.json()["steps"]] == ["pending"] * 9
            assert (await client.post("/api/v1/demo", headers=viewer)).status_code == 403
