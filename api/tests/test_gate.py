import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import FindingOccurrenceRow, FindingRow, RunRow, RunScenarioRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import (
    FindingClass,
    FindingStatus,
    RunScenarioStatus,
    RunStatus,
    Severity,
    UserRole,
    VerdictStatus,
)
from tessa_api.schemas.gate import DEFAULT_GATE_POLICY, GatePolicy
from tessa_api.schemas.gate_decision import GateDecision, GateStatus
from tessa_api.services.gate import (
    Failure,
    GateInputs,
    ScenarioVerdict,
    compose_decision,
)
from tessa_api.settings import Settings
from tests.streams.run_rows import RunRows, World, add_run, create_world
from tests.support import AuthHeaders, MakeUser

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
RUN_ID = uuid.UUID("5f0c2d6e-7c36-4f0a-9d53-2f1a3b0c7e11")


def failure(
    title: str = "Open issue count",
    finding_class: FindingClass = FindingClass.wrong_result,
    severity: Severity = Severity.high,
    status: FindingStatus | None = FindingStatus.new,
    scenario_id: uuid.UUID | None = None,
    run_scenario_id: uuid.UUID | None = None,
    waiver_expires_at: datetime | None = None,
    waiver_by_name: str | None = None,
    known_gap_reason: str | None = None,
) -> Failure:
    scenario = scenario_id or uuid.uuid4()
    return Failure(
        finding_id=uuid.uuid4(),
        scenario_id=scenario,
        scenario_ids=frozenset({scenario}),
        run_scenario_ids=(run_scenario_id or uuid.uuid4(),),
        title=title,
        finding_class=finding_class,
        severity=severity,
        status=status,
        known_gap_reason=known_gap_reason,
        waiver_expires_at=waiver_expires_at,
        waiver_by_name=waiver_by_name,
    )


def verdict(
    status: VerdictStatus | None,
    title: str = "Checkout",
    reason: str | None = None,
    scenario_id: uuid.UUID | None = None,
    run_scenario_id: uuid.UUID | None = None,
) -> ScenarioVerdict:
    return ScenarioVerdict(
        run_scenario_id=run_scenario_id or uuid.uuid4(),
        scenario_id=scenario_id or uuid.uuid4(),
        title=title,
        status=status,
        reason=reason,
    )


def decide(
    findings: Sequence[Failure] = (),
    scenarios: Sequence[ScenarioVerdict] = (),
    policy: GatePolicy = DEFAULT_GATE_POLICY,
    run_status: RunStatus = RunStatus.completed,
    scored: int = 3,
    shadowed: frozenset[uuid.UUID] = frozenset(),
    target_in_shadow: bool = False,
) -> GateDecision:
    return compose_decision(
        GateInputs(
            run_id=RUN_ID,
            run_status=run_status,
            scored=scored,
            findings=tuple(findings),
            scenarios=tuple(scenarios),
            shadowed_scenario_ids=shadowed,
            target_in_shadow=target_in_shadow,
            policy=policy,
        ),
        NOW,
    )


def titles(items: Sequence[Any]) -> list[str]:
    return [item.title for item in items]


def test_a_run_without_failures_passes() -> None:
    decision = decide()

    assert decision.status is GateStatus.pass_
    assert decision.exit_code == 0
    assert decision.summary == "The gate passes."
    assert decision.policy == DEFAULT_GATE_POLICY


def test_a_finding_of_a_blocking_class_blocks() -> None:
    decision = decide([failure()])

    assert decision.status is GateStatus.fail
    assert decision.exit_code == 1
    assert titles(decision.blocked) == ["Open issue count"]
    assert "blocks under the policy" in decision.blocked[0].reason
    assert decision.summary == "The gate fails with 1 blocking item."


def test_a_finding_of_an_advisory_class_only_advises() -> None:
    decision = decide([failure(finding_class=FindingClass.performance, severity=Severity.low)])

    assert decision.status is GateStatus.pass_
    assert decision.exit_code == 0
    assert titles(decision.advisory) == ["Open issue count"]
    assert decision.blocked == []
    assert decision.summary == "The gate passes (1 advisory)."


def test_a_severity_below_the_minimum_only_advises() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_min_severity": Severity.critical})

    decision = decide([failure(severity=Severity.high)], policy=policy)

    assert decision.status is GateStatus.pass_
    assert "below the blocking minimum" in decision.advisory[0].reason


def test_a_valid_waiver_moves_a_known_gap_out_of_the_way() -> None:
    until = NOW + timedelta(days=10)
    known = failure(
        status=FindingStatus.known_gap,
        waiver_expires_at=until,
        waiver_by_name="Asha Rao",
        known_gap_reason="the export is rewritten in December",
    )

    decision = decide([known])

    assert decision.status is GateStatus.pass_
    assert decision.blocked == []
    [item] = decision.waived
    assert item.waived_until == until
    assert item.waived_by == "Asha Rao"
    assert "waived until 2026-11-28" in item.reason
    assert "the export is rewritten in December" in item.reason


def test_an_expired_waiver_blocks_and_says_when_it_expired() -> None:
    expired = failure(
        status=FindingStatus.known_gap,
        waiver_expires_at=NOW - timedelta(days=3),
        waiver_by_name="Asha Rao",
    )

    decision = decide([expired])

    assert decision.status is GateStatus.fail
    assert decision.waived == []
    assert "waiver expired on 2026-11-15" in decision.blocked[0].reason
    assert decision.blocked[0].waived_until is None


def test_an_expired_waiver_of_an_advisory_class_advises_with_the_expiry() -> None:
    expired = failure(
        finding_class=FindingClass.accessibility,
        status=FindingStatus.known_gap,
        waiver_expires_at=NOW - timedelta(days=1),
    )

    decision = decide([expired])

    assert decision.status is GateStatus.pass_
    assert "waiver expired on 2026-11-17" in decision.advisory[0].reason


def test_a_dismissed_finding_only_advises() -> None:
    decision = decide([failure(status=FindingStatus.dismissed)])

    assert decision.status is GateStatus.pass_
    assert decision.advisory[0].reason == "a person dismissed the finding"


def test_a_finding_of_a_scenario_in_shadow_never_blocks() -> None:
    new_scenario = uuid.uuid4()

    decision = decide([failure(scenario_id=new_scenario)], shadowed=frozenset({new_scenario}))

    assert decision.status is GateStatus.pass_
    assert titles(decision.shadowed) == ["Open issue count"]
    assert "the scenario is in shadow" in decision.shadowed[0].reason
    assert decision.summary == "The gate passes (1 in shadow)."


def test_a_finding_of_a_target_in_shadow_never_blocks() -> None:
    decision = decide([failure()], target_in_shadow=True)

    assert decision.status is GateStatus.pass_
    assert "the target is in shadow" in decision.shadowed[0].reason


def test_a_finding_seen_by_a_scenario_outside_shadow_still_blocks() -> None:
    shadow_scenario, steady_scenario = uuid.uuid4(), uuid.uuid4()
    mixed = Failure(
        finding_id=uuid.uuid4(),
        scenario_id=shadow_scenario,
        scenario_ids=frozenset({shadow_scenario, steady_scenario}),
        run_scenario_ids=(uuid.uuid4(), uuid.uuid4()),
        title="Mixed",
        finding_class=FindingClass.wrong_result,
        severity=Severity.high,
        status=FindingStatus.new,
        known_gap_reason=None,
        waiver_expires_at=None,
        waiver_by_name=None,
    )

    decision = decide([mixed], shadowed=frozenset({shadow_scenario}))

    assert decision.status is GateStatus.fail


def test_a_waiver_does_not_lift_the_shadow_label() -> None:
    new_scenario = uuid.uuid4()
    known = failure(
        status=FindingStatus.known_gap,
        waiver_expires_at=NOW + timedelta(days=1),
        scenario_id=new_scenario,
    )

    decision = decide([known], shadowed=frozenset({new_scenario}))

    assert titles(decision.shadowed) == ["Open issue count"]
    assert decision.waived == []


def test_a_failed_scenario_without_a_finding_is_a_wrong_result() -> None:
    decision = decide(scenarios=[verdict(VerdictStatus.fail, title="Checkout")])

    assert decision.status is GateStatus.fail
    [item] = decision.blocked
    assert item.finding_id is None
    assert item.finding_class is FindingClass.wrong_result
    assert item.reason.startswith("no finding is recorded for this scenario yet; ")


def test_a_flaky_scenario_without_a_finding_advises_under_the_default_policy() -> None:
    decision = decide(scenarios=[verdict(VerdictStatus.flaky)])

    assert decision.status is GateStatus.pass_
    assert decision.advisory[0].finding_class is FindingClass.flaky


def test_a_failed_scenario_without_a_finding_in_shadow_never_blocks() -> None:
    scenario = verdict(VerdictStatus.fail)

    decision = decide(scenarios=[scenario], shadowed=frozenset({scenario.scenario_id}))

    assert decision.status is GateStatus.pass_
    assert len(decision.shadowed) == 1


def test_a_scenario_with_a_finding_is_not_counted_twice() -> None:
    run_scenario = uuid.uuid4()
    found = failure(run_scenario_id=run_scenario)
    scenario = verdict(VerdictStatus.fail, run_scenario_id=run_scenario)

    decision = decide([found], [scenario])

    assert len(decision.blocked) == 1
    assert decision.blocked[0].finding_id == found.finding_id
    assert decision.blocked[0].run_scenario_id == run_scenario


def test_an_uncertain_verdict_returns_uncertain_when_the_policy_asks_for_it() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    unsure = verdict(VerdictStatus.uncertain, reason="judge unsure")

    decision = decide(scenarios=[unsure], policy=policy)

    assert decision.status is GateStatus.uncertain
    assert decision.exit_code == 2
    assert decision.uncertain[0].reason == "judge unsure"
    assert decision.summary == "The gate is uncertain with 1 undecided verdict."


def test_an_uncertain_verdict_passes_when_the_policy_allows_it() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": False})

    decision = decide(scenarios=[verdict(VerdictStatus.uncertain)], policy=policy)

    assert decision.status is GateStatus.pass_
    assert decision.exit_code == 0
    assert len(decision.uncertain) == 1
    assert decision.summary == "The gate passes (1 uncertain)."


def test_a_block_wins_over_an_uncertain_verdict() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    decision = decide([failure()], [verdict(VerdictStatus.uncertain)], policy=policy)

    assert decision.status is GateStatus.fail
    assert decision.summary == "The gate fails with 1 blocking item (1 uncertain)."


def test_an_uncertain_scenario_in_shadow_is_not_uncertain() -> None:
    scenario = verdict(VerdictStatus.uncertain)
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    decision = decide(
        scenarios=[scenario], policy=policy, shadowed=frozenset({scenario.scenario_id})
    )

    assert decision.status is GateStatus.pass_
    assert decision.uncertain == []
    assert len(decision.shadowed) == 1


def test_a_scenario_that_errored_without_a_verdict_is_uncertain() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    decision = decide(scenarios=[verdict(None)], policy=policy)

    assert decision.status is GateStatus.uncertain
    assert decision.uncertain[0].reason == "the scenario could not finish"


def test_a_failed_run_blocks() -> None:
    decision = decide(run_status=RunStatus.failed, scored=0)

    assert decision.status is GateStatus.fail
    assert decision.blocked[0].reason == "the run failed before it could finish"


@pytest.mark.parametrize("status", [RunStatus.canceled, RunStatus.budget_exceeded])
def test_a_run_that_stopped_early_is_uncertain(status: RunStatus) -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    decision = decide(run_status=status, policy=policy)

    assert decision.status is GateStatus.uncertain


def test_a_completed_run_without_any_verdict_is_uncertain() -> None:
    policy = DEFAULT_GATE_POLICY.model_copy(update={"block_uncertain": True})

    decision = decide(scored=0, policy=policy)

    assert decision.status is GateStatus.uncertain
    assert decision.uncertain[0].reason == "no scenario gave a verdict"


def test_the_most_severe_item_comes_first() -> None:
    decision = decide(
        [
            failure(title="B high", severity=Severity.high),
            failure(title="A critical", severity=Severity.critical),
            failure(title="A high", severity=Severity.high),
        ]
    )

    assert titles(decision.blocked) == ["A critical", "A high", "B high"]


def test_the_summary_counts_every_other_list() -> None:
    until = NOW + timedelta(days=2)
    scenario = uuid.uuid4()
    decision = decide(
        [
            failure(title="blocks"),
            failure(title="advises", finding_class=FindingClass.performance),
            failure(title="waived", status=FindingStatus.known_gap, waiver_expires_at=until),
            failure(title="shadow", scenario_id=scenario),
        ],
        shadowed=frozenset({scenario}),
    )

    assert decision.summary == (
        "The gate fails with 1 blocking item (1 advisory, 1 waived, 1 in shadow)."
    )


async def finish_run(
    app: FastAPI,
    rows: RunRows,
    verdict_status: str | None,
    status: RunStatus = RunStatus.completed,
) -> None:
    async with app.state.session_factory() as session:
        run = await session.get(RunRow, rows.run_id)
        run_scenario = await session.get(RunScenarioRow, rows.run_scenario_id)
        assert run is not None
        assert run_scenario is not None
        run.status = status
        run_scenario.status = RunScenarioStatus.finished
        if verdict_status is not None:
            run_scenario.verdict = {
                "status": verdict_status,
                "tier": "code",
                "confidence": None,
                "reason_code": None,
                "reason": None,
                "skip_reason": None,
            }
        await session.commit()


async def add_finding(app: FastAPI, world: World, rows: RunRows, **values: Any) -> uuid.UUID:
    finding = FindingRow(
        id=new_id(),
        target_id=world.target_id,
        fingerprint=f"fp-{new_id()}",
        title="Open issue count is wrong",
        class_=FindingClass.wrong_result,
        severity=Severity.high,
        status=FindingStatus.new,
        scenario_id=world.scenario_id,
        first_seen_run_id=rows.run_id,
        last_seen_run_id=rows.run_id,
        **values,
    )
    async with app.state.session_factory() as session:
        session.add(finding)
        await session.flush()
        session.add(
            FindingOccurrenceRow(
                id=new_id(),
                finding_id=finding.id,
                run_id=rows.run_id,
                run_scenario_id=rows.run_scenario_id,
            )
        )
        await session.commit()
    return finding.id


@pytest.fixture
def shadowed_ids(monkeypatch: pytest.MonkeyPatch) -> set[uuid.UUID]:
    shadowed: set[uuid.UUID] = set()

    async def shadowed_scenarios(
        session: Any, scenario_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return shadowed & set(scenario_ids)

    async def target_is_outside_shadow(session: Any, target_id: uuid.UUID) -> bool:
        return False

    monkeypatch.setattr("tessa_api.services.gate.shadowed_scenario_ids", shadowed_scenarios)
    monkeypatch.setattr("tessa_api.services.gate.target_in_shadow", target_is_outside_shadow)
    return shadowed


@pytest.mark.integration
async def test_an_unknown_run_has_no_gate_decision(
    db_app: FastAPI, client: httpx.AsyncClient, make_user: MakeUser, auth_headers: AuthHeaders
) -> None:
    headers = auth_headers(await make_user(UserRole.viewer))

    reply = await client.get(f"/api/v1/runs/{uuid.uuid4()}/gate", headers=headers)

    assert reply.status_code == 404


@pytest.mark.integration
async def test_a_run_that_is_not_finished_has_no_gate_decision_yet(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
) -> None:
    member = await make_user(UserRole.member)
    headers = auth_headers(member)
    rows = await add_run(await create_world(db_app, client, member, headers))

    reply = await client.get(f"/api/v1/runs/{rows.run_id}/gate", headers=headers)

    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "run_not_finished"


@pytest.mark.integration
@pytest.mark.usefixtures("shadowed_ids")
async def test_a_failed_scenario_blocks_for_a_viewer_and_for_the_service_key(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
    settings: Settings,
) -> None:
    member = await make_user(UserRole.member)
    rows = await add_run(await create_world(db_app, client, member, auth_headers(member)))
    await finish_run(db_app, rows, "fail")
    viewer_headers = auth_headers(await make_user(UserRole.viewer))
    service_headers = {"X-Service-Key": settings.service_key.get_secret_value()}

    for headers in (viewer_headers, service_headers):
        reply = await client.get(f"/api/v1/runs/{rows.run_id}/gate", headers=headers)

        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["run_id"] == str(rows.run_id)
        assert body["status"] == "fail"
        assert body["exit_code"] == 1
        assert [item["title"] for item in body["blocked"]] == ["Ask"]
        assert body["blocked"][0]["run_scenario_id"] == str(rows.run_scenario_id)
        assert "policy" in body
        assert body["summary"] == "The gate fails with 1 blocking item."


@pytest.mark.integration
@pytest.mark.usefixtures("shadowed_ids")
async def test_a_passing_run_passes(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
) -> None:
    member = await make_user(UserRole.member)
    headers = auth_headers(member)
    rows = await add_run(await create_world(db_app, client, member, headers))
    await finish_run(db_app, rows, "pass")

    reply = await client.get(f"/api/v1/runs/{rows.run_id}/gate", headers=headers)

    assert reply.status_code == 200
    assert reply.json()["status"] == "pass"
    assert reply.json()["exit_code"] == 0


@pytest.mark.integration
async def test_a_failure_of_a_scenario_in_shadow_is_reported_and_does_not_block(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
    shadowed_ids: set[uuid.UUID],
) -> None:
    member = await make_user(UserRole.member)
    headers = auth_headers(member)
    world = await create_world(db_app, client, member, headers)
    rows = await add_run(world)
    await finish_run(db_app, rows, "fail")
    shadowed_ids.add(world.scenario_id)

    body = (await client.get(f"/api/v1/runs/{rows.run_id}/gate", headers=headers)).json()

    assert body["status"] == "pass"
    assert body["blocked"] == []
    assert [item["title"] for item in body["shadowed"]] == ["Ask"]


@pytest.mark.integration
@pytest.mark.usefixtures("shadowed_ids")
async def test_a_waived_known_gap_does_not_block_and_an_expired_one_does(
    db_app: FastAPI,
    client: httpx.AsyncClient,
    make_user: MakeUser,
    auth_headers: AuthHeaders,
) -> None:
    member = await make_user(UserRole.member)
    headers = auth_headers(member)
    world = await create_world(db_app, client, member, headers)
    waived_rows = await add_run(world)
    expired_rows = await add_run(world)
    for rows in (waived_rows, expired_rows):
        await finish_run(db_app, rows, "fail")
    await add_finding(
        db_app,
        world,
        waived_rows,
        status=FindingStatus.known_gap,
        known_gap_reason="the export is rewritten in December",
        waiver_expires_at=datetime.now(UTC) + timedelta(days=5),
        waiver_by_name="Asha Rao",
    )
    await add_finding(
        db_app,
        world,
        expired_rows,
        status=FindingStatus.known_gap,
        known_gap_reason="the export is rewritten in December",
        waiver_expires_at=datetime.now(UTC) - timedelta(days=5),
        waiver_by_name="Asha Rao",
    )

    waived = (await client.get(f"/api/v1/runs/{waived_rows.run_id}/gate", headers=headers)).json()
    expired = (await client.get(f"/api/v1/runs/{expired_rows.run_id}/gate", headers=headers)).json()

    assert waived["status"] == "pass"
    assert waived["blocked"] == []
    assert waived["waived"][0]["waived_by"] == "Asha Rao"
    assert expired["status"] == "fail"
    assert "waiver expired on" in expired["blocked"][0]["reason"]
