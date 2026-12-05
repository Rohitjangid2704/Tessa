import dataclasses
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import FindingRow
from tessa_api.schemas.enums import (
    FindingClass,
    FindingStatus,
    RunScenarioStatus,
    Tier0Check,
    UserRole,
)
from tessa_api.schemas.steps import Tier0Failure
from tessa_api.services.findings.broken_requirement import broken_requirement_fingerprint
from tessa_api.services.findings.candidates import (
    CandidateInputs,
    ScenarioContext,
    assemble_candidates,
)
from tessa_api.services.findings.signals import StepView
from tessa_api.settings import Settings
from tests.intent_support import (
    CRITERION_ID,
    CRITERION_STATEMENT,
    add_criteria,
    criterion_entry,
    finding_rows,
    new_run_id,
    occurrence_rows,
    put_in_review,
    read_scenario,
    review,
    staff_chat_scenario,
)
from tests.stage_two.support import OPEN_ISSUES, FakeTemporal, SeededTarget, seed_gracie
from tests.support import AuthHeaders, MakeUser, settings_with

NOTE = "The app hides closed rooms although the requirement lists them"
DRY_RUN_REASON = "The page hides closed rooms"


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


@pytest.mark.integration
async def test_accepting_as_a_broken_requirement_opens_a_finding(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    await add_criteria(db_app, seeded.bundle_id, OPEN_ISSUES, [criterion_entry()])
    run_id = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, run_id)
    run_scenario_id = await put_in_review(db_app, scenario_id, run_id, [CRITERION_ID], True)
    response = await review(
        client, member_headers, scenario_id, decision="accept", note=NOTE, broken_requirement=True
    )
    assert response.status_code == 200, response.text
    scenario = response.json()
    assert (scenario["status"], scenario["broken_requirement"]) == ("accepted", True)
    [finding] = await finding_rows(db_app)
    assert finding.class_ is FindingClass.wrong_result
    assert finding.status is FindingStatus.new
    assert finding.scenario_id == scenario_id
    assert finding.first_seen_run_id == run_id
    assert finding.title == f"Requirement {CRITERION_ID} is broken: {scenario['title']}"
    assert scenario["provenance"]["review"]["finding_id"] == str(finding.id)
    [occurrence] = await occurrence_rows(db_app, finding.id)
    assert occurrence.run_id == run_id
    assert occurrence.run_scenario_id == run_scenario_id
    assert occurrence.evidence["criteria"] == [
        {"id": CRITERION_ID, "statement": CRITERION_STATEMENT}
    ]
    assert occurrence.evidence["dry_run_reason"] == DRY_RUN_REASON
    assert occurrence.evidence["review_note"] == NOTE


@pytest.mark.integration
async def test_accepting_again_after_a_new_dry_run_reopens_the_same_finding(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    first_run = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, first_run)
    await put_in_review(db_app, scenario_id, first_run, [CRITERION_ID], True)
    accepted = await review(
        client, member_headers, scenario_id, decision="accept", note=NOTE, broken_requirement=True
    )
    assert accepted.status_code == 200, accepted.text
    [finding] = await finding_rows(db_app)
    async with db_app.state.session_factory() as session:
        stored = await session.get(FindingRow, finding.id)
        assert stored is not None
        stored.status = FindingStatus.resolved
        await session.commit()
    second_run = await new_run_id(client, member_headers, seeded)
    await put_in_review(db_app, scenario_id, second_run, [CRITERION_ID], True)
    again = await review(
        client, member_headers, scenario_id, decision="accept", note=NOTE, broken_requirement=True
    )
    assert again.status_code == 200, again.text
    [reopened] = await finding_rows(db_app)
    assert reopened.id == finding.id
    assert reopened.status is FindingStatus.new
    assert reopened.occurrence_count == 2
    assert reopened.first_seen_run_id == first_run
    assert reopened.last_seen_run_id == second_run
    assert len(await occurrence_rows(db_app, finding.id)) == 2


@pytest.mark.integration
async def test_the_mark_is_refused_unless_every_condition_holds(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    first_run = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, first_run)

    async def refused(**body: Any) -> dict[str, Any]:
        response = await review(client, member_headers, scenario_id, **body)
        assert response.status_code == 422, response.text
        error: dict[str, Any] = response.json()["error"]
        return error

    await put_in_review(db_app, scenario_id, first_run, [CRITERION_ID], False)
    rejected = await refused(decision="reject", note=NOTE, broken_requirement=True)
    assert rejected["code"] == "broken_requirement_not_applicable"
    without_note = await refused(decision="accept", broken_requirement=True)
    assert without_note["details"][0]["code"] == "note_required"
    passed = await refused(decision="accept", note=NOTE, broken_requirement=True)
    assert passed["code"] == "broken_requirement_not_applicable"
    second_run = await new_run_id(client, member_headers, seeded)
    await put_in_review(db_app, scenario_id, second_run, [], True)
    no_criterion = await refused(decision="accept", note=NOTE, broken_requirement=True)
    assert no_criterion["code"] == "broken_requirement_not_applicable"
    scenario = await read_scenario(client, member_headers, scenario_id)
    assert (scenario["status"], scenario["broken_requirement"]) == ("in_review", False)
    assert await finding_rows(db_app) == []


@pytest.mark.integration
async def test_a_plain_accept_leaves_the_mark_off_and_opens_no_finding(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    run_id = await new_run_id(client, member_headers, seeded)
    scenario_id = await staff_chat_scenario(db_app, run_id)
    await put_in_review(db_app, scenario_id, run_id, [CRITERION_ID], False)
    response = await review(client, member_headers, scenario_id, decision="accept")
    assert response.status_code == 200, response.text
    scenario = response.json()
    assert (scenario["status"], scenario["broken_requirement"]) == ("accepted", False)
    assert await finding_rows(db_app) == []


def scenario_context(scenario_id: uuid.UUID, run_scenario_id: uuid.UUID) -> ScenarioContext:
    return ScenarioContext(
        run_scenario_id=run_scenario_id,
        scenario_id=scenario_id,
        title="Staff list open issues",
        family="smart-log",
        feature_id=OPEN_ISSUES,
        role="staff",
        interface_id="chat_sse",
        status=RunScenarioStatus.finished,
        skip_reason=None,
        verdict=None,
        attempts=(),
        broken_criteria=(CRITERION_ID,),
    )


def failing_step(run_scenario_id: uuid.UUID) -> StepView:
    failure = Tier0Failure(
        check=Tier0Check.text_contains, message="text missing", expected="four", actual="three"
    )
    return StepView(
        id=uuid.uuid4(),
        run_scenario_id=run_scenario_id,
        attempt=0,
        index=0,
        label="ask",
        method=None,
        address=None,
        status_code=None,
        ok=True,
        ask=None,
        answer=None,
        tier0_failures=(failure,),
        verdict=None,
        db_checks=(),
    )


def test_a_failing_run_of_a_broken_requirement_scenario_folds_into_its_fingerprint() -> None:
    target_id, scenario_id, run_scenario_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    scenario = scenario_context(scenario_id, run_scenario_id)
    inputs = CandidateInputs(
        target_id=target_id,
        scenarios=(scenario,),
        steps=(failing_step(run_scenario_id),),
        invariant_failures=(),
        violated_probes={},
        feature_kinds={},
        role_levels={},
    )
    folded = assemble_candidates(inputs)
    assert [item.fingerprint for item in folded] == [
        broken_requirement_fingerprint(target_id, scenario_id, [CRITERION_ID])
    ]
    unmarked = dataclasses.replace(scenario, broken_criteria=())
    plain = dataclasses.replace(inputs, scenarios=(unmarked,))
    assert assemble_candidates(plain)[0].fingerprint != folded[0].fingerprint


def test_the_fingerprint_is_stable_per_target_scenario_and_criteria() -> None:
    target_id, scenario_id = uuid.uuid4(), uuid.uuid4()
    fingerprint = broken_requirement_fingerprint(target_id, scenario_id, ["a", "b"])
    assert fingerprint == broken_requirement_fingerprint(target_id, scenario_id, ["b", "a", "a"])
    assert fingerprint != broken_requirement_fingerprint(target_id, uuid.uuid4(), ["a", "b"])
    assert fingerprint != broken_requirement_fingerprint(target_id, scenario_id, ["a"])
    assert fingerprint != broken_requirement_fingerprint(uuid.uuid4(), scenario_id, ["a", "b"])
