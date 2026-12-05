import importlib.util
import sys
from types import ModuleType
from typing import Any

import pytest

from tests.support import API_ROOT

SCRIPT_PATH = API_ROOT.parent / "deploy" / "ci" / "commit_gate.py"
RUN_ID = "5f0c2d6e-7c36-4f0a-9d53-2f1a3b0c7e11"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("commit_gate_script", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate = load_script()


class FakeClient:
    def __init__(self, outcome: Exception | dict[str, Any] | None = None) -> None:
        self.outcome = outcome
        self.paths: list[str] = []

    def send(
        self, method: str, path: str, extra_headers: dict[str, str], deadline: float
    ) -> dict[str, Any]:
        self.paths.append(f"{method} {path}")
        if isinstance(self.outcome, Exception):
            raise self.outcome
        assert self.outcome is not None
        return self.outcome


def item(title: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {
        "title": title,
        "finding_class": "wrong_result",
        "severity": "high",
        "reason": reason,
        "waived_until": None,
        "waived_by": None,
        **extra,
    }


def decision(**sections: Any) -> dict[str, Any]:
    return {
        "run_id": RUN_ID,
        "status": "fail",
        "exit_code": 1,
        "blocked": [],
        "advisory": [],
        "waived": [],
        "shadowed": [],
        "uncertain": [],
        "summary": "The gate fails with 1 blocking item.",
        **sections,
    }


def run_state(failed: int = 0, status: str = "completed") -> Any:
    return gate.RunState(
        run_id=RUN_ID, status=status, passed=3, failed=failed, flaky=0, uncertain=0, skipped=0
    )


def test_every_section_prints_its_items_in_order() -> None:
    lines: list[str] = gate.decision_lines(
        decision(
            blocked=[item("Open issue count", "a wrong result finding blocks")],
            advisory=[item("Slow list", "performance findings only advise", finding_class=None)],
            waived=[
                item(
                    "Old export",
                    "known gap, waived",
                    waived_until="2026-12-01T00:00:00.000Z",
                    waived_by="Asha Rao",
                )
            ],
            shadowed=[item("New login scenario", "the scenario is in shadow")],
            uncertain=[item("Checkout", "the verdict is uncertain", severity=None)],
        )
    )

    assert lines == [
        "commit gate: result fail: The gate fails with 1 blocking item.",
        "Blocked (1)",
        "  - Open issue count [wrong result, high]: a wrong result finding blocks",
        "Advisory (1)",
        "  - Slow list [high]: performance findings only advise",
        "Waived (1)",
        "  - Old export [wrong result, high]: known gap, waived (until 2026-12-01, by Asha Rao)",
        "In shadow (1)",
        "  - New login scenario [wrong result, high]: the scenario is in shadow",
        "Uncertain (1)",
        "  - Checkout [wrong result]: the verdict is uncertain",
    ]


def test_empty_sections_are_left_out() -> None:
    lines: list[str] = gate.decision_lines(
        decision(status="pass", exit_code=0, summary="The gate passes.")
    )

    assert lines == ["commit gate: result pass: The gate passes."]


def test_a_waiver_without_a_date_or_a_name_still_prints() -> None:
    lines: list[str] = gate.decision_lines(decision(waived=[item("Old export", "known gap")]))

    assert lines[-1] == "  - Old export [wrong result, high]: known gap (until no date, by unknown)"


def test_control_characters_and_new_lines_in_text_cannot_start_a_line() -> None:
    hostile = item("Title\n::error::injected\x1b[31m", "reason\r\nsecond\u2028line")

    lines: list[str] = gate.decision_lines(decision(blocked=[hostile]))

    assert len(lines) == 3
    assert lines[2] == "  - Title ::error::injected [31m [wrong result, high]: reason second line"


def test_very_long_text_is_cut() -> None:
    lines: list[str] = gate.decision_lines(decision(blocked=[item("T", "x" * 1000)]))

    assert lines[2].endswith("...")
    assert len(lines[2]) < 400


def test_items_that_are_not_objects_are_skipped() -> None:
    lines: list[str] = gate.decision_lines(decision(blocked=["text", item("Real", "why")]))

    assert lines[1] == "Blocked (1)"
    assert len(lines) == 3


@pytest.mark.parametrize("code", [0, 1, 2])
def test_a_valid_exit_code_is_returned(code: int) -> None:
    assert gate.decision_exit_code({"exit_code": code}) == code


@pytest.mark.parametrize("value", [3, -1, True, "1", None, 1.0])
def test_an_invalid_exit_code_is_an_error(value: Any) -> None:
    with pytest.raises(gate.GateError):
        gate.decision_exit_code({"exit_code": value})


def test_a_missing_exit_code_is_an_error() -> None:
    with pytest.raises(gate.GateError):
        gate.decision_exit_code({})


def test_the_decision_is_read_from_the_gate_route() -> None:
    client = FakeClient(decision())

    assert gate.fetch_decision(client, RUN_ID, 0.0) == decision()
    assert client.paths == [f"GET /api/v1/runs/{RUN_ID}/gate"]


def test_an_older_api_without_the_route_gives_no_decision() -> None:
    client = FakeClient(gate.GateHttpError("not found", 404))

    assert gate.fetch_decision(client, RUN_ID, 0.0) is None


def test_other_http_errors_stay_errors() -> None:
    client = FakeClient(gate.GateHttpError("conflict", 409))

    with pytest.raises(gate.GateHttpError):
        gate.fetch_decision(client, RUN_ID, 0.0)


def test_the_exit_code_is_the_one_of_the_decision(capsys: pytest.CaptureFixture[str]) -> None:
    client = FakeClient(decision(status="pass", exit_code=0, summary="The gate passes."))

    code = gate.gate_result(client, RUN_ID, run_state(failed=1), 0.0)

    assert code == 0
    assert capsys.readouterr().out == "commit gate: result pass: The gate passes.\n"


def test_a_missing_route_falls_back_to_the_old_rule(capsys: pytest.CaptureFixture[str]) -> None:
    client = FakeClient(gate.GateHttpError("not found", 404))

    code = gate.gate_result(client, RUN_ID, run_state(failed=1), 0.0)

    assert code == 1
    output = capsys.readouterr().out
    assert "using the built-in rule" in output
    assert "result fail (completed: pass 3 fail 1" in output


def test_a_canceled_run_is_an_error_without_asking_the_api(
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = FakeClient(AssertionError("the gate route must not be called"))

    code = gate.gate_result(client, RUN_ID, run_state(status="canceled"), 0.0)

    assert code == 3
    assert client.paths == []
    assert "no verdict (the run was canceled)" in capsys.readouterr().out
