import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import JsonValue

from tessa_api.schemas.bundle import Feature, Invariant
from tessa_api.schemas.enums import (
    InvariantPack,
    OracleApproval,
    SkipReason,
    VerdictStatus,
    VerdictTier,
)
from tessa_api.services.invariants.oracle_evidence import EVIDENCE_ROW_LIMIT, ORACLE_EVALUATION_CAP
from tessa_worker.invariants.contracts import InvariantOutcome
from tessa_worker.invariants.oracle import (
    EVIDENCE_ROW_CHARS,
    ORACLE_FAILED,
    ORACLE_NOT_APPROVED,
    OracleRun,
    cap_skipped_outcome,
    evaluate_oracle_invariant,
    failed_run,
    is_not_approved,
    oracle_invariants_of,
)
from tessa_worker.invariants.oracle_checks import (
    after_write_budget,
    end_of_run_budget,
    is_write_scenario,
    result_row_of,
    split_by_budget,
)
from tests.invariants.support import chat_step, http_step

RULE = "No order stays pending for more than a day"


@dataclass
class FakeRunner:
    approval: OracleApproval | None = OracleApproval.approved
    result: OracleRun = field(default_factory=lambda: rows_run([]))
    failure: Exception | None = None
    delay_seconds: float = 0.0
    asked: list[tuple[str, dict[str, JsonValue]]] = field(default_factory=list)

    async def approval_of(self, name: str) -> OracleApproval | None:
        return self.approval

    async def run(self, name: str, params: Mapping[str, JsonValue]) -> OracleRun:
        self.asked.append((name, dict(params)))
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        if self.failure is not None:
            raise self.failure
        return self.result


def rows_run(rows: list[dict[str, JsonValue]], truncated: bool = False) -> OracleRun:
    return OracleRun(row_count=len(rows), rows=rows, rows_truncated=truncated, error=None)


def rule(**overrides: Any) -> Invariant:
    base: dict[str, Any] = {
        "id": "no_stuck_orders",
        "rule": RULE,
        "check": "oracle",
        "oracle": "stuck_orders",
        "params": {"stale_after_days": 1, "status": "pending"},
    }
    return Invariant.model_validate({**base, **overrides})


def feature(kind: str) -> Feature:
    return Feature.model_validate(
        {"id": "orders.do", "area": "Orders", "kind": kind, "description": "Does orders"}
    )


async def evaluated(runner: FakeRunner, **overrides: Any) -> InvariantOutcome:
    return await evaluate_oracle_invariant(rule(**overrides), runner)


async def test_an_oracle_that_returns_no_rows_passes_the_rule() -> None:
    runner = FakeRunner()
    outcome = await evaluated(runner)
    assert outcome.status is VerdictStatus.pass_
    assert outcome.evidence is None
    assert outcome.skip_reason is None
    assert (outcome.pack, outcome.tier) == (InvariantPack.target, VerdictTier.code)


async def test_the_oracle_runs_once_with_the_parameters_of_the_rule() -> None:
    runner = FakeRunner()
    await evaluated(runner)
    assert runner.asked == [("stuck_orders", {"stale_after_days": 1, "status": "pending"})]


async def test_one_returned_row_fails_the_rule_and_is_kept_as_evidence() -> None:
    runner = FakeRunner(result=rows_run([{"order_id": 7, "status": "pending"}]))
    outcome = await evaluated(runner)
    assert outcome.status is VerdictStatus.fail
    assert outcome.signal == "invariant no_stuck_orders violated"
    assert "1 row " in outcome.message
    assert outcome.evidence is not None
    assert outcome.evidence.oracle == "stuck_orders"
    assert outcome.evidence.row_count == 1
    assert outcome.evidence.rows == [{"order_id": 7, "status": "pending"}]


async def test_only_the_first_five_rows_are_kept_as_evidence() -> None:
    many = [{"order_id": number} for number in range(EVIDENCE_ROW_LIMIT + 3)]
    outcome = await evaluated(FakeRunner(result=rows_run(many)))
    assert outcome.status is VerdictStatus.fail
    assert outcome.evidence is not None
    assert outcome.evidence.row_count == len(many)
    assert outcome.evidence.rows == many[:EVIDENCE_ROW_LIMIT]
    assert f"{len(many)} rows" in outcome.message


async def test_rows_cut_by_the_row_cap_are_reported_as_at_least() -> None:
    outcome = await evaluated(FakeRunner(result=rows_run([{"a": 1}, {"a": 2}], truncated=True)))
    assert outcome.status is VerdictStatus.fail
    assert "at least 2 rows" in outcome.message
    assert outcome.evidence is not None
    assert outcome.evidence.rows_truncated is True


async def test_a_very_long_row_is_cut_to_a_bounded_text() -> None:
    outcome = await evaluated(FakeRunner(result=rows_run([{"note": "x" * 5000}])))
    assert outcome.evidence is not None
    (kept,) = outcome.evidence.rows
    assert set(kept) == {"row"}
    assert isinstance(kept["row"], str)
    assert len(kept["row"]) <= EVIDENCE_ROW_CHARS


@pytest.mark.parametrize("approval", [OracleApproval.unreviewed, OracleApproval.rejected])
async def test_an_oracle_that_is_not_approved_is_not_run_and_leaves_the_rule_uncertain(
    approval: OracleApproval,
) -> None:
    runner = FakeRunner(approval=approval, result=rows_run([{"order_id": 7}]))
    outcome = await evaluated(runner)
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_NOT_APPROVED}:")
    assert is_not_approved(outcome)
    assert runner.asked == []


async def test_an_oracle_the_bundle_does_not_have_leaves_the_rule_uncertain() -> None:
    runner = FakeRunner(approval=None)
    outcome = await evaluated(runner)
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_FAILED}:")
    assert not is_not_approved(outcome)
    assert runner.asked == []


async def test_an_oracle_that_reports_an_error_leaves_the_rule_uncertain() -> None:
    runner = FakeRunner(result=failed_run("the truth database refused the connection"))
    outcome = await evaluated(runner)
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_FAILED}:")
    assert "refused the connection" in outcome.message
    assert outcome.evidence is None


async def test_an_oracle_that_raises_leaves_the_rule_uncertain_without_the_error_text() -> None:
    outcome = await evaluated(FakeRunner(failure=RuntimeError("password=hunter2")))
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_FAILED}:")
    assert "RuntimeError" in outcome.message
    assert "hunter2" not in outcome.message


async def test_an_oracle_that_takes_too_long_leaves_the_rule_uncertain() -> None:
    runner = FakeRunner(delay_seconds=5.0)
    outcome = await evaluate_oracle_invariant(rule(), runner, timeout_seconds=0.01)
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_FAILED}:")


async def test_a_rule_that_names_no_oracle_is_uncertain() -> None:
    outcome = await evaluate_oracle_invariant(rule(oracle=None), FakeRunner())
    assert outcome.status is VerdictStatus.uncertain
    assert outcome.message.startswith(f"{ORACLE_FAILED}:")


def test_only_the_rules_with_the_oracle_check_are_picked_from_the_bundle() -> None:
    declared = [rule(), rule(id="other", check="code", oracle=None), rule(id="third")]
    assert [item.id for item in oracle_invariants_of(declared)] == ["no_stuck_orders", "third"]


def test_a_write_feature_makes_a_write_scenario_whatever_its_steps() -> None:
    assert is_write_scenario(feature("write"), [http_step(0, method="GET")])


def test_a_post_step_makes_a_write_scenario_without_a_feature() -> None:
    assert is_write_scenario(None, [http_step(0), http_step(1, method="POST")])
    assert is_write_scenario(feature("read"), [http_step(0, method="delete")])


def test_reads_and_chats_are_not_write_scenarios() -> None:
    steps = [http_step(0), http_step(1, method="HEAD"), chat_step(2)]
    assert not is_write_scenario(feature("read"), steps)
    assert not is_write_scenario(None, [])


def test_the_budget_after_a_write_keeps_one_evaluation_per_rule_for_the_end_of_the_run() -> None:
    assert after_write_budget(used=0, declared=3) == ORACLE_EVALUATION_CAP - 3
    assert after_write_budget(used=ORACLE_EVALUATION_CAP - 3, declared=3) == 0
    assert after_write_budget(used=ORACLE_EVALUATION_CAP, declared=3) == 0


def test_the_budget_at_the_end_of_the_run_is_what_is_left_of_the_cap() -> None:
    assert end_of_run_budget(used=0) == ORACLE_EVALUATION_CAP
    assert end_of_run_budget(used=ORACLE_EVALUATION_CAP - 1) == 1
    assert end_of_run_budget(used=ORACLE_EVALUATION_CAP + 4) == 0


def test_rules_already_checked_are_not_chosen_again_and_the_budget_cuts_the_rest() -> None:
    declared = [rule(id="a"), rule(id="b"), rule(id="c"), rule(id="d")]
    chosen, over = split_by_budget(declared, done={"a"}, budget=2)
    assert [item.id for item in chosen] == ["b", "c"]
    assert [item.id for item in over] == ["d"]
    assert split_by_budget(declared, done={"a", "b", "c", "d"}, budget=5) == ([], [])
    assert split_by_budget(declared, done=set(), budget=0)[0] == []


def test_a_rule_left_out_by_the_cap_is_skipped_with_the_budget_reason() -> None:
    outcome = cap_skipped_outcome(rule(), ORACLE_EVALUATION_CAP)
    assert outcome.status is VerdictStatus.skipped
    assert outcome.skip_reason is SkipReason.budget_exceeded


async def test_a_violation_is_stored_as_a_result_with_its_evidence_and_no_attempt() -> None:
    outcome = await evaluated(FakeRunner(result=rows_run([{"order_id": 7}])))
    run_id, run_scenario_id = uuid.uuid4(), uuid.uuid4()
    row = result_row_of(run_id, run_scenario_id, outcome)
    assert (row.run_id, row.run_scenario_id, row.attempt) == (run_id, run_scenario_id, None)
    assert row.invariant_id == "no_stuck_orders"
    assert row.pack is InvariantPack.target
    assert row.status is VerdictStatus.fail
    assert row.evidence == {
        "oracle": "stuck_orders",
        "row_count": 1,
        "rows_truncated": False,
        "rows": [{"order_id": 7}],
    }
    assert result_row_of(run_id, run_scenario_id, outcome).id == row.id
    assert result_row_of(run_id, None, outcome).id != row.id


async def test_a_passing_result_carries_no_evidence() -> None:
    row = result_row_of(uuid.uuid4(), None, await evaluated(FakeRunner()))
    assert row.status is VerdictStatus.pass_
    assert row.evidence is None
