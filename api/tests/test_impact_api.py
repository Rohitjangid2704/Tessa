import copy
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import BundleRow, ScenarioRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import ScenarioOrigin, ScenarioStatus, UserRole
from tessa_api.settings import Settings
from tests.stage_one import create_target
from tests.stage_two.support import (
    CREATE_ISSUE,
    LOGIN_STAFF,
    OPEN_ISSUES,
    FakeTemporal,
    SeededTarget,
    seed_gracie,
)
from tests.support import AuthHeaders, MakeUser, settings_with

pytestmark = pytest.mark.integration

CODE = {
    OPEN_ISSUES: ["app/smart_log/**", "app/routes/issues.py"],
    CREATE_ISSUE: ["app/smart_log/**", "app/write/*.py"],
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(data_dir=tmp_path / "data")


@pytest.fixture
async def member_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.member))


@pytest.fixture
async def viewer_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.viewer))


@pytest.fixture
def temporal(db_app: FastAPI) -> FakeTemporal:
    fake = FakeTemporal()
    db_app.state.temporal = fake
    return fake


@pytest.fixture
async def seeded(
    client: httpx.AsyncClient, member_headers: dict[str, str], temporal: FakeTemporal
) -> SeededTarget:
    return await seed_gracie(client, member_headers)


def impact_path(target_id: str) -> str:
    return f"/api/v1/targets/{target_id}/impact"


async def set_code(app: FastAPI, bundle_id: str, code: dict[str, list[str]]) -> None:
    async with app.state.session_factory() as session:
        bundle = await session.get(BundleRow, uuid.UUID(bundle_id))
        assert bundle is not None
        assert bundle.manifest is not None
        manifest = copy.deepcopy(bundle.manifest)
        for feature in manifest["features"]:
            if feature["id"] in code:
                feature["code"] = code[feature["id"]]
        bundle.manifest = manifest
        await session.commit()


async def add_scenario(
    app: FastAPI,
    seeded: SeededTarget,
    feature_id: str,
    title: str,
    origin: ScenarioOrigin = ScenarioOrigin.authored,
    status: ScenarioStatus = ScenarioStatus.accepted,
    synthetic: bool = False,
) -> str:
    parsed: dict[str, Any] = {"schema_version": 1, "role": "staff", "interface_id": "chat_sse"}
    if synthetic:
        parsed["synthetic"] = True
    scenario_id = new_id()
    row = ScenarioRow(
        id=scenario_id,
        target_id=uuid.UUID(seeded.target_id),
        bundle_id=uuid.UUID(seeded.bundle_id),
        feature_id=feature_id,
        title=title,
        family="area",
        origin=origin,
        status=status,
        yaml="schema_version: 1\n",
        parsed=parsed,
        validation={"valid": True, "errors": [], "warnings": []},
    )
    async with app.state.session_factory() as session:
        session.add(row)
        await session.commit()
    return str(scenario_id)


async def post_impact(
    client: httpx.AsyncClient, headers: dict[str, str], target_id: str, **body: Any
) -> httpx.Response:
    return await client.post(impact_path(target_id), json=body, headers=headers)


async def test_changed_paths_select_the_accepted_scenarios_of_their_features(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await set_code(db_app, seeded.bundle_id, CODE)
    smoke = await add_scenario(
        db_app, seeded, CREATE_ISSUE, "create smoke", origin=ScenarioOrigin.bundle_example
    )
    other = await add_scenario(db_app, seeded, OPEN_ISSUES, "open authored")
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open draft", status=ScenarioStatus.draft)
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open synthetic", synthetic=True)
    await add_scenario(db_app, seeded, LOGIN_STAFF, "login authored")

    response = await post_impact(
        client,
        viewer_headers,
        seeded.target_id,
        paths=[
            "app/smart_log/models.py",
            "app/routes/issues.py",
            "docs/readme.md",
            "app/write/issue.py",
            "app/smart_log/models.py",
        ],
    )
    assert response.status_code == 200, response.text
    impact = response.json()
    assert impact["target_id"] == seeded.target_id
    assert impact["bundle_id"] == seeded.bundle_id
    assert sorted(impact["feature_ids"]) == sorted([OPEN_ISSUES, CREATE_ISSUE])
    matched = {item["feature_id"]: item["matched_paths"] for item in impact["features"]}
    assert matched == {
        OPEN_ISSUES: ["app/smart_log/models.py", "app/routes/issues.py"],
        CREATE_ISSUE: ["app/smart_log/models.py", "app/write/issue.py"],
    }
    assert impact["unmapped_paths"] == ["docs/readme.md"]
    assert impact["scenario_ids"] == [smoke, other]
    assert impact["scenario_count_by_feature"] == {OPEN_ISSUES: 1, CREATE_ISSUE: 1}
    assert impact["total_scenarios"] == 2
    assert impact["truncated"] is False
    assert impact["fallback"] == "none"
    assert impact["unscoped_reason"] is None
    assert impact["note"]


async def test_the_limit_cuts_the_list_and_says_so(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await set_code(db_app, seeded.bundle_id, CODE)
    smoke = await add_scenario(
        db_app, seeded, OPEN_ISSUES, "open smoke", origin=ScenarioOrigin.bundle_example
    )
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open a")
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open b")

    response = await post_impact(
        client, viewer_headers, seeded.target_id, paths=["app/routes/issues.py"], limit=1
    )
    assert response.status_code == 200, response.text
    impact = response.json()
    assert impact["scenario_ids"] == [smoke]
    assert impact["total_scenarios"] == 3
    assert impact["scenario_count_by_feature"] == {OPEN_ISSUES: 3}
    assert impact["truncated"] is True


async def test_paths_no_feature_claims_select_nothing(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await set_code(db_app, seeded.bundle_id, CODE)
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open authored")

    response = await post_impact(
        client, viewer_headers, seeded.target_id, paths=["README.md", "deploy/ci.yml"]
    )
    assert response.status_code == 200, response.text
    impact = response.json()
    assert impact["feature_ids"] == []
    assert impact["features"] == []
    assert impact["scenario_ids"] == []
    assert impact["unmapped_paths"] == ["README.md", "deploy/ci.yml"]
    assert impact["fallback"] == "none"
    assert impact["unscoped_reason"] is None


async def test_a_bundle_without_code_patterns_falls_back_to_the_smoke_tier(
    client: httpx.AsyncClient,
    viewer_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    smoke_open = await add_scenario(
        db_app, seeded, OPEN_ISSUES, "open smoke", origin=ScenarioOrigin.bundle_example
    )
    smoke_login = await add_scenario(
        db_app, seeded, LOGIN_STAFF, "login smoke", origin=ScenarioOrigin.bundle_example
    )
    await add_scenario(db_app, seeded, OPEN_ISSUES, "open authored")

    response = await post_impact(client, viewer_headers, seeded.target_id, paths=["app/x.py"])
    assert response.status_code == 200, response.text
    impact = response.json()
    assert impact["fallback"] == "smoke_tier"
    assert "code patterns" in impact["unscoped_reason"]
    assert impact["feature_ids"] == []
    assert impact["unmapped_paths"] == []
    assert sorted(impact["scenario_ids"]) == sorted([smoke_open, smoke_login])
    assert impact["total_scenarios"] == 2
    assert impact["truncated"] is False


async def test_a_target_without_a_valid_bundle_has_nothing_to_map(
    client: httpx.AsyncClient, member_headers: dict[str, str]
) -> None:
    target = await create_target(client, member_headers, name="No bundle")
    response = await post_impact(client, member_headers, str(target["id"]), paths=["app/x.py"])
    assert response.status_code == 200, response.text
    impact = response.json()
    assert impact["bundle_id"] is None
    assert impact["fallback"] == "none"
    assert impact["scenario_ids"] == []
    assert impact["unscoped_reason"]


async def test_the_request_is_checked_and_needs_a_token_and_a_known_target(
    client: httpx.AsyncClient, viewer_headers: dict[str, str], seeded: SeededTarget
) -> None:
    unknown = await post_impact(client, viewer_headers, str(uuid.uuid4()), paths=["a.py"])
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"
    anonymous = await client.post(impact_path(seeded.target_id), json={"paths": ["a.py"]})
    assert anonymous.status_code == 401
    for body in (
        {"paths": []},
        {"paths": ["a.py"], "limit": 0},
        {"paths": ["a.py"], "limit": 201},
        {"paths": [""]},
        {"paths": ["x" * 501]},
        {"paths": [f"f{index}.py" for index in range(2001)]},
        {},
    ):
        response = await client.post(
            impact_path(seeded.target_id), json=body, headers=viewer_headers
        )
        assert response.status_code == 422, body
