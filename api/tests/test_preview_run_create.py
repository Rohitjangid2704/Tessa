import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import select, update

from tessa_api.db.models import RunRow, Target
from tessa_api.schemas.enums import TargetTier, UserRole
from tessa_api.schemas.runs import OVERLAY_MAX_ENTRIES, RunConfigSnapshot, RunCreate
from tessa_api.services.vault import vault_from_settings
from tessa_api.settings import Settings
from tests.stage_two.support import (
    RUNS_PATH,
    FakeTemporal,
    SeededTarget,
    plan_body,
    post_run,
    seed_gracie,
)
from tests.support import AuthHeaders, MakeUser, settings_with

PREVIEW_URL = "https://pr-42.preview.test"
PRODUCTION_URL = "https://shop.example.com"
COMMIT_SHA = "9fceb02d0ae598e95dc970b74767f19372d61af8"
MARKER = {"path": "/__qa/build", "expected_text": COMMIT_SHA}
PREVIEW_DSN = "postgresql://preview:preview-secret-1@db.preview.test:5432/pr42"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(data_dir=tmp_path / "data")


@pytest.fixture
async def member_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def admin_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.admin))


@pytest.fixture
def temporal(db_app: FastAPI) -> FakeTemporal:
    fake = FakeTemporal()
    db_app.state.temporal = fake
    return fake


def run_body(seeded: SeededTarget, **preview: Any) -> dict[str, Any]:
    return {"plan": plan_body(seeded.target_id, saved=False), **preview}


async def run_rows(app: FastAPI) -> list[RunRow]:
    async with app.state.session_factory() as session:
        return list((await session.scalars(select(RunRow))).all())


def error_of(response: httpx.Response) -> dict[str, Any]:
    error: dict[str, Any] = response.json()["error"]
    return error


def plan_selection() -> dict[str, Any]:
    return {"plan_id": str(uuid.uuid4())}


def test_the_override_is_normalised_to_a_lowercase_origin() -> None:
    shouted = f" {PREVIEW_URL.upper()}/ "
    body = RunCreate.model_validate({**plan_selection(), "base_url_override": shouted})
    assert body.base_url_override == PREVIEW_URL


@pytest.mark.parametrize(
    "address",
    [
        "https://pr-42.preview.test/app",
        "https://pr-42.preview.test?x=1",
        "https://pr-42.preview.test#top",
        "https://user:pass@pr-42.preview.test",
        "https://@pr-42.preview.test",
        "ftp://pr-42.preview.test",
        "pr-42.preview.test",
        "https://pr-42.preview.test:0",
        "https://pr-42.preview.test:99999",
    ],
)
def test_an_override_that_is_not_a_plain_origin_is_refused(address: str) -> None:
    with pytest.raises(ValidationError, match="base_url_override"):
        RunCreate.model_validate({**plan_selection(), "base_url_override": address})


@pytest.mark.parametrize("sha", ["abc123", "g" * 40, "a" * 65, ""])
def test_a_commit_sha_needs_seven_to_sixty_four_hex_characters(sha: str) -> None:
    with pytest.raises(ValidationError):
        RunCreate.model_validate({**plan_selection(), "commit_sha": sha})


def test_a_commit_sha_is_stored_in_lowercase() -> None:
    body = RunCreate.model_validate({**plan_selection(), "commit_sha": "ABCDEF1"})
    assert body.commit_sha == "abcdef1"


def test_the_overlay_is_bounded_and_its_names_are_variable_names() -> None:
    too_many = {f"VAR_{index}": "x" for index in range(OVERLAY_MAX_ENTRIES + 1)}
    with pytest.raises(ValidationError):
        RunCreate.model_validate({**plan_selection(), "environment_overlay": too_many})
    for bad_name in ("lower", "1ST", "WITH-DASH", ""):
        with pytest.raises(ValidationError):
            RunCreate.model_validate({**plan_selection(), "environment_overlay": {bad_name: "x"}})
    with pytest.raises(ValidationError):
        RunCreate.model_validate({**plan_selection(), "environment_overlay": {"NAME": ""}})


def test_the_overlay_values_are_not_shown_in_the_representation() -> None:
    body = RunCreate.model_validate(
        {**plan_selection(), "environment_overlay": {"TRUTH_DB_DSN": PREVIEW_DSN}}
    )
    assert "preview-secret-1" not in repr(body)


def test_an_old_snapshot_without_the_preview_fields_still_parses() -> None:
    snapshot = RunConfigSnapshot.model_validate(
        {
            "bundle_id": None,
            "bundle_version": None,
            "bundle_hash": None,
            "seed_hash": None,
            "clock": None,
            "models": None,
            "probe_bank_version": None,
            "prompt_template_versions": {},
            "scenario_versions": {},
        }
    )
    assert (snapshot.marker, snapshot.commit_sha, snapshot.environment_overlay_names) == (
        None,
        None,
        None,
    )


@pytest.mark.integration
async def test_a_preview_run_keeps_its_override_marker_and_commit_in_the_snapshot(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    response = await post_run(
        client,
        member_headers,
        run_body(
            seeded,
            base_url_override=f"{PREVIEW_URL.upper()}/",
            marker=MARKER,
            commit_sha=COMMIT_SHA.upper(),
        ),
    )
    assert response.status_code == 202, response.text
    [run] = await run_rows(db_app)
    assert run.config_snapshot["base_url_override"] == PREVIEW_URL
    assert run.config_snapshot["marker"] == MARKER
    assert run.config_snapshot["commit_sha"] == COMMIT_SHA
    assert run.config_snapshot["environment_overlay_names"] is None
    assert run.environment_overlay is None
    detail = (await client.get(f"{RUNS_PATH}/{run.id}", headers=member_headers)).json()
    assert detail["config_snapshot"]["base_url_override"] == PREVIEW_URL
    assert detail["config_snapshot"]["commit_sha"] == COMMIT_SHA
    assert temporal.started[0].argument["run_id"] == str(run.id)


@pytest.mark.integration
async def test_a_marker_without_an_override_checks_the_shared_target(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    response = await post_run(client, member_headers, run_body(seeded, marker=MARKER))
    assert response.status_code == 202, response.text
    [run] = await run_rows(db_app)
    assert run.config_snapshot["base_url_override"] is None
    assert run.config_snapshot["marker"] == MARKER
    assert run.config_snapshot["commit_sha"] is None


@pytest.mark.integration
async def test_a_run_without_preview_fields_records_none_of_them(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    assert (await post_run(client, member_headers, run_body(seeded))).status_code == 202
    [run] = await run_rows(db_app)
    snapshot = run.config_snapshot
    assert snapshot["base_url_override"] is None
    assert snapshot["marker"] is None
    assert snapshot["commit_sha"] is None
    assert snapshot["environment_overlay_names"] is None
    assert run.environment_overlay is None


@pytest.mark.integration
@pytest.mark.parametrize(
    "bad",
    [
        {"base_url_override": "https://pr-42.preview.test/app"},
        {"base_url_override": "https://user:pass@pr-42.preview.test"},
        {"commit_sha": "not-a-sha"},
        {"marker": {"path": "no-slash", "expected_text": "x"}},
        {"marker": {"path": "/ok", "expected_text": ""}},
    ],
)
async def test_invalid_preview_fields_are_refused_before_any_run_exists(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
    bad: dict[str, Any],
) -> None:
    seeded = await seed_gracie(client, member_headers)
    response = await post_run(client, member_headers, run_body(seeded, **bad))
    assert response.status_code == 422
    assert error_of(response)["code"] == "validation_failed"
    assert await run_rows(db_app) == []
    assert temporal.started == []


@pytest.mark.integration
async def test_an_override_on_a_production_address_is_refused(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    response = await post_run(
        client, member_headers, run_body(seeded, base_url_override=PRODUCTION_URL)
    )
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "override_not_allowed"
    assert error["details"][0]["loc"] == ["body", "base_url_override"]
    assert await run_rows(db_app) == []
    assert temporal.started == []


async def make_production_tier(app: FastAPI, target_id: str) -> None:
    async with app.state.session_factory() as session:
        await session.execute(
            update(Target)
            .where(Target.id == uuid.UUID(target_id))
            .values(tier=TargetTier.production)
        )
        await session.commit()


@pytest.mark.integration
async def test_an_override_on_a_production_target_needs_allow_production(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    await make_production_tier(db_app, seeded.target_id)
    refused = await post_run(
        client, member_headers, run_body(seeded, base_url_override=PREVIEW_URL), key="prod-over-1"
    )
    assert refused.status_code == 422
    assert error_of(refused)["code"] == "override_not_allowed"
    assert await run_rows(db_app) == []
    patched = await client.patch(
        f"/api/v1/targets/{seeded.target_id}",
        json={"allow_production": True},
        headers=admin_headers,
    )
    assert patched.status_code == 200, patched.text
    allowed = await post_run(
        client, member_headers, run_body(seeded, base_url_override=PREVIEW_URL), key="prod-over-2"
    )
    assert allowed.status_code == 202, allowed.text
    [run] = await run_rows(db_app)
    assert run.read_only is True
    assert run.config_snapshot["base_url_override"] == PREVIEW_URL


@pytest.mark.integration
async def test_the_overlay_is_stored_encrypted_and_the_snapshot_keeps_only_the_names(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    overlay = {"TRUTH_DB_DSN": PREVIEW_DSN, "SMART_LOG_TENANT_ID": "tenant-preview"}
    response = await post_run(
        client,
        member_headers,
        run_body(seeded, base_url_override=PREVIEW_URL, environment_overlay=overlay),
    )
    assert response.status_code == 202, response.text
    [run] = await run_rows(db_app)
    assert run.config_snapshot["environment_overlay_names"] == [
        "SMART_LOG_TENANT_ID",
        "TRUTH_DB_DSN",
    ]
    stored = run.environment_overlay
    assert stored is not None
    assert set(stored) == set(overlay)
    assert all(stored[name] != value for name, value in overlay.items())
    assert "preview-secret-1" not in str(run.config_snapshot) + str(stored)
    vault = vault_from_settings(db_app.state.settings)
    assert {
        name: vault.decrypt(token.encode()).get_secret_value() for name, token in stored.items()
    } == overlay
    detail = await client.get(f"{RUNS_PATH}/{run.id}", headers=member_headers)
    assert "preview-secret-1" not in detail.text
    assert "environment_overlay" not in detail.json()


@pytest.mark.integration
async def test_an_overlay_may_only_name_variables_the_bundle_declares(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    temporal: FakeTemporal,
) -> None:
    seeded = await seed_gracie(client, member_headers)
    overlay = {"TRUTH_DB_DSN": PREVIEW_DSN, "NOT_DECLARED": "x", "ALSO_NO": "y"}
    response = await post_run(client, member_headers, run_body(seeded, environment_overlay=overlay))
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "overlay_unknown_variable"
    assert [detail["loc"] for detail in error["details"]] == [
        ["body", "environment_overlay", "ALSO_NO"],
        ["body", "environment_overlay", "NOT_DECLARED"],
    ]
    assert "preview-secret-1" not in response.text
    assert await run_rows(db_app) == []
    assert temporal.started == []
