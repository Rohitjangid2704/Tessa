import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import (
    FindingOccurrenceRow,
    FindingRow,
    RunRow,
    RunScenarioRow,
    ScenarioRow,
)
from tessa_api.ids import new_id
from tessa_api.schemas.enums import (
    FindingClass,
    FindingStatus,
    RunScenarioStatus,
    Severity,
    UserRole,
)
from tessa_api.schemas.temporal import DedupeMatch, FindingCandidate, UpsertDecision
from tessa_api.services.findings.resolution import Resolution, resolve_findings_after_run
from tessa_api.services.findings.upsert import upsert_decisions
from tessa_api.services.findings.verification import (
    RunOrigin,
    outcome_of_passing_run,
    run_origin,
)
from tessa_api.settings import Settings
from tests.loop.support import accepted_scenarios
from tests.stage_two.run_support import start_run
from tests.stage_two.support import OPEN_ISSUES, FakeTemporal, SeededTarget, seed_gracie
from tests.support import AuthHeaders, MakeUser, settings_with

PREVIEW_URL = "https://pr-42.preview.example.test"
COMMIT = "9f3c2a1b7d8e4f60a5b1c2d3e4f5a6b7c8d9e0f1"
FINGERPRINT = "fp-verified"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(data_dir=tmp_path / "data")


@pytest.fixture
async def member_headers(db_app: FastAPI, make_user: MakeUser, auth_headers: AuthHeaders) -> Any:
    return auth_headers(await make_user(UserRole.member))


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


async def new_run(
    client: httpx.AsyncClient, headers: dict[str, str], seeded: SeededTarget
) -> uuid.UUID:
    handle = await start_run(client, headers, seeded, key=f"run-{uuid.uuid4()}")
    return uuid.UUID(handle["run_id"])


async def set_snapshot(app: FastAPI, run_id: uuid.UUID, **values: str) -> None:
    async with app.state.session_factory() as session:
        run = await session.get(RunRow, run_id)
        assert run is not None
        run.config_snapshot = {**run.config_snapshot, **values}
        await session.commit()


async def add_run_scenario(
    app: FastAPI, run_id: uuid.UUID, scenario_id: uuid.UUID, verdict_status: str
) -> uuid.UUID:
    async with app.state.session_factory() as session:
        scenario = await session.get(ScenarioRow, scenario_id)
        assert scenario is not None
        row = RunScenarioRow(
            id=new_id(),
            run_id=run_id,
            scenario_id=scenario_id,
            scenario_version=scenario.version,
            role="staff",
            interface_id="chat_sse",
            attempts_total=1,
            status=RunScenarioStatus.finished,
            verdict={
                "status": verdict_status,
                "tier": "code",
                "confidence": None,
                "reason_code": None,
                "reason": None,
                "skip_reason": None,
            },
        )
        session.add(row)
        await session.commit()
        return row.id


async def verifying_finding(
    app: FastAPI, target_id: str, run_id: uuid.UUID, run_scenario_id: uuid.UUID
) -> uuid.UUID:
    finding_id = new_id()
    async with app.state.session_factory() as session:
        session.add(
            FindingRow(
                id=finding_id,
                target_id=uuid.UUID(target_id),
                fingerprint=FINGERPRINT,
                title="Open issue count is wrong",
                class_=FindingClass.wrong_result,
                severity=Severity.high,
                status=FindingStatus.verifying,
                status_changed_at=datetime.now(UTC) - timedelta(days=1),
                first_seen_run_id=run_id,
                last_seen_run_id=run_id,
            )
        )
        await session.flush()
        session.add(
            FindingOccurrenceRow(
                id=new_id(),
                finding_id=finding_id,
                run_id=run_id,
                run_scenario_id=run_scenario_id,
                attempt=0,
            )
        )
        await session.commit()
    return finding_id


async def finding_row(app: FastAPI, finding_id: uuid.UUID) -> FindingRow:
    async with app.state.session_factory() as session:
        row: FindingRow | None = await session.get(FindingRow, finding_id)
        assert row is not None
        return row


async def resolve(app: FastAPI, run_id: uuid.UUID) -> list[Resolution]:
    async with app.state.session_factory() as session:
        resolutions = await resolve_findings_after_run(session, run_id)
        await session.commit()
        return resolutions


def failing_decision(run_scenario_id: uuid.UUID, finding_id: uuid.UUID) -> UpsertDecision:
    found = FindingCandidate(
        fingerprint=FINGERPRINT,
        finding_class=FindingClass.wrong_result,
        severity=Severity.high,
        title="Open issue count is wrong",
        invariant_id=None,
        scenario_id=None,
        run_scenario_id=run_scenario_id,
        step_id=None,
        attempt=1,
        feature_id=OPEN_ISSUES,
        interface_id="chat_sse",
        role="staff",
        family=None,
        signal="expected <n> open issues",
        embedding_text="Open issue count is wrong",
        evidence={},
        expected=4,
        actual=3,
        embedding=None,
    )
    match = DedupeMatch(
        fingerprint=FINGERPRINT,
        kind="exact",
        finding_id=finding_id,
        similarity=None,
        possible_duplicate_of=None,
    )
    return UpsertDecision(candidate=found, match=match)


@pytest.fixture
async def case(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> tuple[uuid.UUID, uuid.UUID]:
    scenarios = await accepted_scenarios(db_app, client, member_headers, seeded)
    first = await new_run(client, member_headers, seeded)
    failing = await add_run_scenario(db_app, first, scenarios.chat, "fail")
    finding_id = await verifying_finding(db_app, seeded.target_id, first, failing)
    return finding_id, scenarios.chat


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        (None, "resolve"),
        ("", "resolve"),
        ("   ", "resolve"),
        (PREVIEW_URL, "verify"),
        (f" {PREVIEW_URL} ", "verify"),
    ],
)
def test_only_a_non_empty_override_makes_a_pass_a_verification(
    override: str | None, expected: str
) -> None:
    assert outcome_of_passing_run(override) == expected


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (None, RunOrigin(None, None)),
        ({}, RunOrigin(None, None)),
        ({"base_url_override": 5, "commit_sha": ["x"]}, RunOrigin(None, None)),
        ({"base_url_override": PREVIEW_URL}, RunOrigin(PREVIEW_URL, None)),
        (
            {"base_url_override": f"{PREVIEW_URL} ", "commit_sha": f" {COMMIT}"},
            RunOrigin(PREVIEW_URL, COMMIT),
        ),
        ({"base_url_override": None, "commit_sha": COMMIT}, RunOrigin(None, COMMIT)),
    ],
)
def test_the_origin_of_a_run_is_read_from_its_snapshot(
    snapshot: Mapping[str, Any] | None, expected: RunOrigin
) -> None:
    assert run_origin(snapshot) == expected


@pytest.mark.integration
async def test_a_passing_preview_run_verifies_the_finding_and_does_not_resolve_it(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
) -> None:
    finding_id, scenario_id = case
    preview = await new_run(client, member_headers, seeded)
    await set_snapshot(db_app, preview, base_url_override=PREVIEW_URL, commit_sha=COMMIT)
    await add_run_scenario(db_app, preview, scenario_id, "pass")

    resolutions = await resolve(db_app, preview)

    assert [(item.finding_id, item.outcome) for item in resolutions] == [(finding_id, "verify")]
    row = await finding_row(db_app, finding_id)
    assert row.status is FindingStatus.verifying
    assert row.verified_commit == COMMIT
    assert row.verified_run_id == preview
    assert row.verified_url == PREVIEW_URL
    assert row.verified_at is not None
    assert set(resolutions[0].changes) == {"verified_commit", "verified_at", "verified_url"}


@pytest.mark.integration
async def test_a_preview_run_without_a_commit_records_the_run_only(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
) -> None:
    finding_id, scenario_id = case
    preview = await new_run(client, member_headers, seeded)
    await set_snapshot(db_app, preview, base_url_override=PREVIEW_URL)
    await add_run_scenario(db_app, preview, scenario_id, "pass")

    await resolve(db_app, preview)

    row = await finding_row(db_app, finding_id)
    assert row.status is FindingStatus.verifying
    assert row.verified_commit is None
    assert row.verified_run_id == preview
    assert row.verified_at is not None


@pytest.mark.integration
@pytest.mark.parametrize("verdict_status", ["fail", "flaky", "uncertain", "skipped"])
async def test_a_preview_run_that_does_not_pass_verifies_nothing(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
    verdict_status: str,
) -> None:
    finding_id, scenario_id = case
    preview = await new_run(client, member_headers, seeded)
    await set_snapshot(db_app, preview, base_url_override=PREVIEW_URL, commit_sha=COMMIT)
    await add_run_scenario(db_app, preview, scenario_id, verdict_status)

    assert await resolve(db_app, preview) == []

    row = await finding_row(db_app, finding_id)
    assert (row.verified_commit, row.verified_run_id, row.verified_at) == (None, None, None)


@pytest.mark.integration
async def test_a_passing_run_on_the_target_resolves_the_finding_and_keeps_the_record(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
) -> None:
    finding_id, scenario_id = case
    preview = await new_run(client, member_headers, seeded)
    await set_snapshot(db_app, preview, base_url_override=PREVIEW_URL, commit_sha=COMMIT)
    await add_run_scenario(db_app, preview, scenario_id, "pass")
    await resolve(db_app, preview)

    shared = await new_run(client, member_headers, seeded)
    await add_run_scenario(db_app, shared, scenario_id, "pass")
    resolutions = await resolve(db_app, shared)

    assert [(item.finding_id, item.outcome) for item in resolutions] == [(finding_id, "resolve")]
    row = await finding_row(db_app, finding_id)
    assert row.status is FindingStatus.resolved
    assert row.verified_commit == COMMIT
    assert row.verified_run_id == preview


@pytest.mark.integration
async def test_a_passing_run_on_the_target_resolves_a_finding_that_was_never_verified(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
) -> None:
    finding_id, scenario_id = case
    shared = await new_run(client, member_headers, seeded)
    await add_run_scenario(db_app, shared, scenario_id, "pass")

    resolutions = await resolve(db_app, shared)

    assert [(item.finding_id, item.outcome) for item in resolutions] == [(finding_id, "resolve")]
    row = await finding_row(db_app, finding_id)
    assert row.status is FindingStatus.resolved
    assert row.verified_commit is None
    assert row.verified_run_id is None


@pytest.mark.integration
async def test_a_later_failing_occurrence_clears_the_verification(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
    case: tuple[uuid.UUID, uuid.UUID],
) -> None:
    finding_id, scenario_id = case
    preview = await new_run(client, member_headers, seeded)
    await set_snapshot(db_app, preview, base_url_override=PREVIEW_URL, commit_sha=COMMIT)
    await add_run_scenario(db_app, preview, scenario_id, "pass")
    await resolve(db_app, preview)

    later = await new_run(client, member_headers, seeded)
    failing = await add_run_scenario(db_app, later, scenario_id, "fail")
    async with db_app.state.session_factory() as session:
        outcome = await upsert_decisions(session, later, [failing_decision(failing, finding_id)])
        await session.commit()

    row = await finding_row(db_app, finding_id)
    assert row.status is FindingStatus.in_fix
    assert (row.verified_commit, row.verified_run_id, row.verified_at, row.verified_url) == (
        None,
        None,
        None,
        None,
    )
    updated = next(event for event in outcome.events if event.type == "finding.updated")
    changes = updated.payload["changes"]
    assert changes["verified_commit"] == {"from": COMMIT, "to": None}
    assert changes["verified_url"] == {"from": PREVIEW_URL, "to": None}
    assert changes["status"] == {"from": "verifying", "to": "in_fix"}
