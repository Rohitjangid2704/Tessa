import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from tessa_api.schemas.enums import (
    Confidence,
    ExplanationOpinion,
    FindingClass,
    FindingStatus,
    Severity,
    UserRole,
)
from tessa_api.schemas.evidence_pack import (
    EvidenceExplanation,
    EvidenceFailure,
    EvidenceKnownGap,
    EvidencePack,
)
from tessa_api.schemas.reports import TrustBlock
from tessa_api.schemas.run_stats import TierMix
from tessa_api.schemas.runs import Run
from tessa_api.schemas.traceability import TraceabilityView
from tessa_api.services.evidence_pack_html import render_evidence_html
from tessa_api.settings import Settings
from tests.stage_two.support import (
    FakeTemporal,
    SeededTarget,
    plan_body,
    post_run,
    seed_gracie,
)
from tests.support import AuthHeaders, MakeUser, settings_with

RUN_ID = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
TARGET_ID = uuid.UUID("00000000-0000-4000-8000-0000000000b2")
FINDING_ID = uuid.UUID("00000000-0000-4000-8000-0000000000c3")
GAP_ID = uuid.UUID("00000000-0000-4000-8000-0000000000d4")
NOW = datetime(2026, 11, 18, 9, 30, tzinfo=UTC)
BASE_URL = "https://tessa.example.test/"
HOSTILE_TITLE = "<script>alert(1)</script> rooms list"
UNKNOWN_RUN_ID = "00000000-0000-4000-8000-000000000000"


class StandInGate(BaseModel):
    outcome: str
    blocking: list[dict[str, str]]
    waived: list[str]


def make_run() -> Run:
    return Run.model_validate(
        {
            "id": str(RUN_ID),
            "kind": "suite",
            "target_id": str(TARGET_ID),
            "plan_id": None,
            "status": "completed",
            "counters": {
                "scenarios_total": 2,
                "scenarios_done": 2,
                "pass": 1,
                "fail": 1,
                "flaky": 0,
                "uncertain": 0,
                "skipped": 0,
                "steps_recorded": 6,
            },
            "budget": {"max_usd": 5.0, "spent_usd": 0.4, "max_minutes": 30, "elapsed_ms": 61000},
            "read_only": False,
            "started_at": "2026-11-18T09:00:00Z",
            "finished_at": "2026-11-18T09:01:01Z",
            "created_at": "2026-11-18T08:59:00Z",
            "trigger": "manual",
            "bundle_id": None,
            "config_snapshot": {
                "bundle_id": None,
                "bundle_version": 3,
                "bundle_hash": "a" * 64,
                "seed_hash": None,
                "clock": None,
                "models": None,
                "probe_bank_version": None,
                "prompt_template_versions": {},
                "scenario_versions": {},
            },
            "event_head_seq": 4,
            "workflow_id": f"execute-run-{RUN_ID}",
            "temporal_ui_url": None,
            "stop_requested_at": None,
            "created_by": str(uuid.uuid4()),
        }
    )


def make_trust() -> TrustBlock:
    return TrustBlock(
        suite_power=0.8,
        mutants=10,
        mutation_measured_at=NOW,
        judge_agreement=None,
        judge_labels=4,
        verdicts_by_tier=TierMix(code=5, laya=1, judge=0, human=0),
        uncertain=1,
        pass_hat_k=0.5,
        flaky_rate=0.0,
    )


def make_traceability() -> TraceabilityView:
    proving = {
        "scenario_id": str(uuid.uuid4()),
        "key": "rooms-list",
        "title": "Staff list the rooms",
        "status": "accepted",
        "broken_requirement": False,
        "last_verdict": {
            "status": "pass",
            "tier": "code",
            "confidence": 1.0,
            "reason_code": None,
            "reason": None,
            "skip_reason": None,
        },
        "last_run_id": str(RUN_ID),
    }
    origin = {"kind": "requirement", "ref": None, "by": None}
    return TraceabilityView.model_validate(
        {
            "target_id": str(TARGET_ID),
            "bundle_id": str(uuid.uuid4()),
            "criteria": [
                {
                    "id": "rooms.list",
                    "feature_id": "rooms",
                    "statement": "Staff see every room of their property",
                    "origin": origin,
                    "scenarios": [proving],
                },
                {
                    "id": "rooms.empty",
                    "feature_id": "rooms",
                    "statement": "An empty property shows a message",
                    "origin": origin,
                    "scenarios": [],
                },
            ],
            "criteria_without_scenarios": ["rooms.empty"],
            "scenarios_without_criteria": [],
            "coverage": {"cells_total": 4, "cells_covered": 3, "cells_proving_criteria": 1},
        }
    )


def make_pack(
    failures: list[EvidenceFailure] | None = None, gaps: list[EvidenceKnownGap] | None = None
) -> EvidencePack:
    return EvidencePack.model_construct(
        schema_version=1,
        generated_at=NOW,
        run=make_run(),
        target_name="Gracie",
        bundle_version=3,
        gate=StandInGate(
            outcome="blocked",
            blocking=[{"finding": "Rooms list is wrong", "reason": "wrong_result"}],
            waived=[],
        ),
        trust=make_trust(),
        traceability=make_traceability(),
        failures=[] if failures is None else failures,
        known_gaps=[] if gaps is None else gaps,
    )


def explained_failure() -> EvidenceFailure:
    return EvidenceFailure(
        finding_id=FINDING_ID,
        title=HOSTILE_TITLE,
        finding_class=FindingClass.wrong_result,
        severity=Severity.high,
        status=FindingStatus.triaged,
        scenario_title="Staff list the rooms",
        criteria=["rooms.list"],
        explanation=EvidenceExplanation(
            opinion=ExplanationOpinion.app_bug,
            root_cause="The query drops rooms of <b>closed</b> wings",
            confidence=Confidence.high,
            files=["src/rooms/query.ts:12-40"],
            commit="abc1234",
            text="Full explanation as pasted",
        ),
    )


def unexplained_failure() -> EvidenceFailure:
    return EvidenceFailure(
        finding_id=uuid.uuid4(),
        title="Slow rooms export",
        finding_class=FindingClass.performance,
        severity=Severity.low,
        status=FindingStatus.new,
        scenario_title=None,
        criteria=[],
        explanation=None,
    )


def expired_gap() -> EvidenceKnownGap:
    return EvidenceKnownGap(
        finding_id=GAP_ID,
        title="Export drops the header row",
        reason="Fix planned after the migration",
        waived_until=datetime(2026, 10, 1, tzinfo=UTC),
        waived_by="Jordan Lee",
        expired=True,
    )


def valid_gap() -> EvidenceKnownGap:
    return EvidenceKnownGap(
        finding_id=uuid.uuid4(),
        title="Tooltip is cut off",
        reason="Cosmetic",
        waived_until=None,
        waived_by=None,
        expired=False,
    )


def test_the_page_has_every_section_in_order() -> None:
    html = render_evidence_html(make_pack(), BASE_URL)

    positions = [
        html.index(f"<h2>{heading}</h2>")
        for heading in ("Decision", "Trust", "Traceability", "Failures", "Known gaps")
    ]
    assert positions == sorted(positions)
    assert f"Tessa evidence pack for run {RUN_ID}" in html
    assert "https://tessa.example.test/runs/" in html


def test_the_decision_is_listed_from_the_gate_fields() -> None:
    html = render_evidence_html(make_pack(), BASE_URL)

    assert "blocked" in html
    assert "Rooms list is wrong" in html
    assert "<h3>Blocking</h3>" in html


def test_traceability_names_criteria_without_a_scenario() -> None:
    html = render_evidence_html(make_pack(), BASE_URL)

    assert "rooms.list" in html
    assert "Staff list the rooms" in html
    assert "No scenario proves this criterion" in html
    assert "1 of 2 criteria have no live scenario" in html


def test_a_failure_shows_its_explanation_and_text_from_the_app_is_escaped() -> None:
    html = render_evidence_html(make_pack(failures=[explained_failure()]), BASE_URL)

    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; rooms list" in html
    assert "<b>closed</b>" not in html
    assert "&lt;b&gt;closed&lt;/b&gt;" in html
    assert "app bug, high confidence" in html
    assert "src/rooms/query.ts:12-40" in html
    assert "abc1234" in html
    assert "rooms.list" in html
    assert f"https://tessa.example.test/findings/{FINDING_ID}" in html
    assert "Full explanation as pasted" in html


def test_a_failure_without_an_explanation_says_so() -> None:
    html = render_evidence_html(make_pack(failures=[unexplained_failure()]), BASE_URL)

    assert "No structured explanation has been recorded." in html


def test_failures_are_ordered_by_severity() -> None:
    html = render_evidence_html(
        make_pack(failures=[unexplained_failure(), explained_failure()]), BASE_URL
    )

    assert html.index("alert(1)") < html.index("Slow rooms export")


def test_known_gaps_show_the_reason_the_owner_and_an_expired_waiver() -> None:
    html = render_evidence_html(make_pack(gaps=[expired_gap(), valid_gap()]), BASE_URL)

    assert "Fix planned after the migration" in html
    assert "Jordan Lee" in html
    assert "2026-10-01 00:00:00 UTC" in html
    assert ">expired<" in html
    assert ">valid<" in html


def test_an_empty_pack_says_what_is_missing_in_each_section() -> None:
    html = render_evidence_html(make_pack(), BASE_URL)

    assert "No finding with an occurrence in this run is still open." in html
    assert "The target has no known gap." in html


def test_the_fields_of_the_pack_are_the_agreed_ones() -> None:
    assert set(EvidencePack.model_fields) == {
        "schema_version",
        "generated_at",
        "run",
        "target_name",
        "bundle_version",
        "gate",
        "trust",
        "traceability",
        "failures",
        "known_gaps",
    }
    assert set(EvidenceFailure.model_fields) == {
        "finding_id",
        "title",
        "finding_class",
        "severity",
        "status",
        "scenario_title",
        "criteria",
        "explanation",
    }
    assert set(EvidenceKnownGap.model_fields) == {
        "finding_id",
        "title",
        "reason",
        "waived_until",
        "waived_by",
        "expired",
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


def pack_path(run_id: str, suffix: str = "") -> str:
    return f"/api/v1/runs/{run_id}/evidence-pack{suffix}"


@pytest.mark.integration
@pytest.mark.parametrize("suffix", ["", ".html"])
async def test_an_unknown_run_has_no_evidence_pack(
    client: httpx.AsyncClient, viewer_headers: dict[str, str], suffix: str
) -> None:
    reply = await client.get(pack_path(UNKNOWN_RUN_ID, suffix), headers=viewer_headers)

    assert reply.status_code == 404
    assert reply.json()["error"]["code"] == "not_found"


@pytest.mark.integration
@pytest.mark.parametrize("suffix", ["", ".html"])
async def test_a_run_that_has_not_finished_has_no_evidence_pack_yet(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    viewer_headers: dict[str, str],
    seeded: SeededTarget,
    suffix: str,
) -> None:
    body = {"plan": plan_body(seeded.target_id, saved=False)}
    started = await post_run(client, member_headers, body)
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]

    reply = await client.get(pack_path(run_id, suffix), headers=viewer_headers)

    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "evidence_pack_not_ready"


@pytest.mark.integration
async def test_the_evidence_pack_needs_a_signed_in_user(
    client: httpx.AsyncClient, db_app: FastAPI
) -> None:
    reply = await client.get(pack_path(UNKNOWN_RUN_ID))

    assert reply.status_code == 401
