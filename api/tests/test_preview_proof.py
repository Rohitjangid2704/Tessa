import importlib.util
import sys
from types import ModuleType
from typing import Any

import pytest

from tests.support import API_ROOT

SCRIPT_PATH = API_ROOT.parent / "deploy" / "ci" / "preview_proof.py"
TARGET_ID = "5f0c2d6e-7c36-4f0a-9d53-2f1a3b0c7e11"
SCENARIO_ID = "11111111-1111-4111-8111-111111111111"
OTHER_SCENARIO_ID = "22222222-2222-4222-8222-222222222222"
FINDING_ID = "9a8b7c6d-1111-4222-8333-444455556666"
COMMIT = "abc1234567890def"
MARKER_COMMENT = "<!-- tessa-preview-proof -->"
BASE_ENVIRON = {
    "TESSA_API_URL": "http://api.test:8000/",
    "TESSA_SERVICE_KEY": "service-key-value",
}


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("preview_proof_script", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


proof = load_script()


def scenario_item(
    scenario_id: str, status: str | None, title: str = "Login works", reason: str = ""
) -> dict[str, Any]:
    verdict = None if status is None else {"status": status, "reason": reason or None}
    return {
        "id": f"rs-{scenario_id[:4]}",
        "scenario_id": scenario_id,
        "title": title,
        "status": "finished",
        "verdict": verdict,
    }


def step(index: int, label: str, status: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "index": index,
        "attempt": 0,
        "label": label,
        "verdict": {"status": status, "reason": reason},
    }


def make_data(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "commit": COMMIT,
        "preview_url": "https://pr-7.preview.example.test",
        "scenario_ids": [SCENARIO_ID],
        "before_status": "completed",
        "after_status": "completed",
        "before_scenarios": [scenario_item(SCENARIO_ID, "fail")],
        "after_scenarios": [scenario_item(SCENARIO_ID, "pass")],
        "before_details": {
            SCENARIO_ID: {
                "steps": [
                    step(0, "open the page", "pass"),
                    step(1, "submit the form", "fail", "expected 200, got 500"),
                ]
            }
        },
        "after_details": {
            SCENARIO_ID: {
                "steps": [step(0, "open the page", "pass"), step(1, "submit the form", "pass")]
            }
        },
        "marker": proof.Marker(path="/__qa/build", expected_text="build-7"),
        "marker_error": None,
        "overlay_names": [],
        "findings": [],
        "before_link": "https://tessa.example.test/runs/aaaa",
        "after_link": "https://tessa.example.test/runs/bbbb",
    }
    values.update(overrides)
    return proof.ProofData(**values)


def test_fixed_scenario_shows_both_steps_and_verifies_without_resolving() -> None:
    data = make_data()

    comment = proof.build_comment(data)

    assert comment.splitlines()[0] == MARKER_COMMENT
    assert "## Tessa preview proof for `abc1234567`" in comment
    assert "| Login works | fail | pass |" in comment
    assert "### Failing before, passing after" in comment
    assert "- Before, step 2 `submit the form` fail: expected 200, got 500" in comment
    assert "- After, step 2 `submit the form` passed." in comment
    assert "Verified on `abc1234567`, not resolved until the shared target passes." in comment
    assert "Marker: confirmed. `/__qa/build` contained `build-7`" in comment
    assert "[before, shared target](https://tessa.example.test/runs/aaaa) (completed)" in comment
    assert "[after, preview](https://tessa.example.test/runs/bbbb) (completed)" in comment
    assert proof.exit_code_of(data) == proof.EXIT_PASS


def test_scenario_that_fails_after_is_not_verified() -> None:
    data = make_data(after_scenarios=[scenario_item(SCENARIO_ID, "fail")])

    comment = proof.build_comment(data)

    assert "| Login works | fail | fail |" in comment
    assert "### Failing before, passing after" not in comment
    assert "Not verified on `abc1234567`" in comment
    assert "Result: **fail**" in comment
    assert proof.exit_code_of(data) == proof.EXIT_FAIL


def test_flaky_after_counts_as_a_failure() -> None:
    data = make_data(after_scenarios=[scenario_item(SCENARIO_ID, "flaky")])

    assert proof.exit_code_of(data) == proof.EXIT_FAIL


def test_uncertain_after_is_exit_two() -> None:
    data = make_data(after_scenarios=[scenario_item(SCENARIO_ID, "uncertain")])

    assert proof.exit_code_of(data) == proof.EXIT_UNCERTAIN
    assert "Result: **uncertain**" in proof.build_comment(data)


def test_missing_verdict_and_missing_scenario_are_uncertain() -> None:
    no_verdict = make_data(after_scenarios=[scenario_item(SCENARIO_ID, None)])
    missing = make_data(after_scenarios=[])

    assert proof.exit_code_of(no_verdict) == proof.EXIT_UNCERTAIN
    assert proof.exit_code_of(missing) == proof.EXIT_UNCERTAIN
    assert "| Login works | fail | not run |" in proof.build_comment(missing)
    assert "| Login works | fail | no verdict |" in proof.build_comment(no_verdict)


def test_one_failing_scenario_fails_a_set_that_otherwise_passes() -> None:
    data = make_data(
        scenario_ids=[SCENARIO_ID, OTHER_SCENARIO_ID],
        before_scenarios=[
            scenario_item(SCENARIO_ID, "fail"),
            scenario_item(OTHER_SCENARIO_ID, "pass"),
        ],
        after_scenarios=[
            scenario_item(SCENARIO_ID, "pass"),
            scenario_item(OTHER_SCENARIO_ID, "fail"),
        ],
    )

    assert proof.exit_code_of(data) == proof.EXIT_FAIL


def test_a_run_that_did_not_complete_cannot_pass() -> None:
    data = make_data(after_status="budget_exceeded")

    assert proof.exit_code_of(data) == proof.EXIT_UNCERTAIN


def test_canceled_after_run_without_a_failure_is_an_error() -> None:
    data = make_data(after_status="canceled", after_scenarios=[])

    assert proof.exit_code_of(data) == proof.EXIT_ERROR


def test_refused_marker_leaves_the_after_column_empty_and_is_uncertain() -> None:
    data = make_data(
        after_status=None,
        after_scenarios=[],
        after_link=None,
        marker_error="POST /api/v1/runs answered HTTP 409 (marker_mismatch: text not found)",
    )

    comment = proof.build_comment(data)

    assert proof.exit_code_of(data) == proof.EXIT_UNCERTAIN
    assert "Marker: not confirmed. POST /api/v1/runs answered HTTP 409" in comment
    assert "after: not started" in comment
    assert "Verified on" not in comment


def test_marker_line_when_no_marker_was_given() -> None:
    comment = proof.build_comment(make_data(marker=None))

    assert "Marker: not checked, no marker was given." in comment


def test_overlay_names_are_shown_and_values_are_not() -> None:
    comment = proof.build_comment(make_data(overlay_names=["DATABASE_URL", "API_TOKEN"]))

    assert "`DATABASE_URL`, `API_TOKEN`" in comment
    assert "The values are not shown." in comment


def test_missing_step_details_do_not_break_the_comment() -> None:
    comment = proof.build_comment(make_data(before_details={}, after_details={}))

    assert "- Before: no failing step was recorded." in comment
    assert "- After: the scenario passes." in comment


def test_step_reason_falls_back_to_the_scenario_reason() -> None:
    data = make_data(
        before_details={
            SCENARIO_ID: {
                "verdict": {"status": "fail", "reason": "the total was wrong"},
                "steps": [step(0, "read total", "fail")],
            }
        },
        after_details={SCENARIO_ID: {"steps": [step(0, "read total", "pass")]}},
    )

    assert "step 1 `read total` fail: the total was wrong" in proof.build_comment(data)


def test_hostile_text_cannot_inject_markup_a_second_marker_or_a_log_command() -> None:
    hostile = (
        f"x | y `z` [a](http://evil.test) {MARKER_COMMENT} @everyone"
        "\n::set-output name=a::b\x1b[31m"
    )
    data = make_data(
        before_scenarios=[scenario_item(SCENARIO_ID, "fail", title=hostile)],
        after_scenarios=[scenario_item(SCENARIO_ID, "pass", title=hostile)],
        before_details={
            SCENARIO_ID: {"steps": [step(0, hostile, "fail", hostile)]},
        },
        findings=[{"id": FINDING_ID, "title": hostile, "status": "verifying"}],
    )

    comment = proof.build_comment(data)

    assert comment.count(MARKER_COMMENT) == 1
    assert "\x1b" not in comment
    assert "x \\| y \\`z\\` \\[a\\](http://evil.test)" in comment
    assert "&lt;!-- tessa-preview-proof --&gt;" in comment
    assert "&#64;everyone" in comment
    assert not any(line.startswith("::") for line in comment.splitlines())
    table_rows = [line for line in comment.splitlines() if line.startswith("| x")]
    assert len(table_rows) == 1


def test_long_api_text_is_capped() -> None:
    data = make_data(
        before_details={SCENARIO_ID: {"steps": [step(0, "go", "fail", "r" * 5000)]}},
    )

    comment = proof.build_comment(data)

    assert "r" * 400 not in comment
    assert "..." in comment


def test_finding_verified_on_this_commit_is_not_resolved() -> None:
    finding = {
        "id": FINDING_ID,
        "title": "Total is wrong",
        "status": "verifying",
        "verified_commit": COMMIT,
        "verified_url": "https://pr-7.preview.example.test",
    }

    line = proof.finding_line(finding, COMMIT)

    assert "Total is wrong (`9a8b7c6d`)" in line
    assert "status `verifying`" in line
    assert "verified on `abc1234567` at `https://pr-7.preview.example.test`" in line
    assert line.endswith("not resolved until the shared target passes")


def test_finding_without_a_matching_commit_is_not_verified() -> None:
    other = {"id": FINDING_ID, "title": "T", "status": "in_fix", "verified_commit": "ffff0000aaaa"}
    none = {"id": FINDING_ID, "title": "T", "status": "in_fix", "verified_commit": None}

    assert proof.finding_line(other, COMMIT).endswith("not verified on this commit")
    assert proof.finding_line(none, COMMIT).endswith("not verified on this commit")


def test_resolved_finding_is_reported_as_resolved() -> None:
    finding = {"id": FINDING_ID, "title": "T", "status": "resolved", "verified_commit": COMMIT}

    assert proof.finding_line(finding, COMMIT).endswith("already resolved")


def test_commit_prefixes_match_only_from_seven_characters() -> None:
    assert proof.commit_matches("abc1234", COMMIT)
    assert proof.commit_matches(COMMIT, "ABC1234567")
    assert not proof.commit_matches("abc12", COMMIT)
    assert not proof.commit_matches("abd1234", COMMIT)


def test_log_safe_breaks_workflow_commands() -> None:
    text = "::error::boom\n  ##[warning]x\nfine"

    lines = proof.log_safe(text).splitlines()

    assert not lines[0].startswith("::")
    assert "##[" not in lines[1]
    assert lines[2] == "fine"


def test_fit_comment_cuts_a_long_body() -> None:
    body = MARKER_COMMENT + "x" * 70000

    fitted = proof.fit_comment(body)

    assert fitted.startswith(MARKER_COMMENT)
    assert len(fitted) < 61000
    assert proof.fit_comment("short") == "short"


def test_overlay_accepts_literals_and_environment_references() -> None:
    overlay = proof.parse_overlay(
        ["DATABASE_URL=@PREVIEW_DB", "FEATURE=on", "EQUATION=a=b"], {"PREVIEW_DB": "postgres://x"}
    )

    assert overlay == {
        "DATABASE_URL": "postgres://x",
        "FEATURE": "on",
        "EQUATION": "a=b",
    }


def test_overlay_reference_to_a_missing_variable_is_an_error_without_values() -> None:
    with pytest.raises(proof.ProofError, match="PREVIEW_DB, which is not set"):
        proof.parse_overlay(["DATABASE_URL=@PREVIEW_DB"], {"PREVIEW_DB": ""})
    with pytest.raises(proof.ProofError, match="PREVIEW_DB, which is not set"):
        proof.parse_overlay(["DATABASE_URL=@PREVIEW_DB"], {})


@pytest.mark.parametrize(
    "items",
    [["NOVALUE"], ["1BAD=x"], ["BAD NAME=x"], ["A=1", "A=2"], ["A=@not a name"]],
)
def test_overlay_rejects_malformed_entries(items: list[str]) -> None:
    with pytest.raises(proof.ProofError):
        proof.parse_overlay(items, {})


def test_overlay_error_never_echoes_a_secret_value() -> None:
    with pytest.raises(proof.ProofError) as caught:
        proof.parse_overlay(["BAD NAME=super-secret-value"], {})

    assert "super-secret-value" not in str(caught.value)


def test_config_from_minimal_arguments() -> None:
    config = proof.parse_config(
        [
            "--target-id", TARGET_ID.upper(),
            "--preview-url", "https://pr-7.preview.example.test/",
            "--commit", "ABC1234567",
            "--scenario-id", SCENARIO_ID,
            "--scenario-id", SCENARIO_ID,
            "--finding-id", FINDING_ID,
        ],
        BASE_ENVIRON,
    )  # fmt: skip

    assert config.api_url == "http://api.test:8000"
    assert config.target_id == TARGET_ID
    assert config.preview_url == "https://pr-7.preview.example.test"
    assert config.commit == "abc1234567"
    assert config.scenario_ids == (SCENARIO_ID,)
    assert config.finding_ids == (FINDING_ID,)
    assert config.marker is None
    assert config.github is None
    assert config.max_seconds == 30 * 60


def test_config_reads_the_commit_and_the_pull_request_from_github_variables() -> None:
    environ = {
        **BASE_ENVIRON,
        "GITHUB_SHA": "0123456789abcdef",
        "GITHUB_TOKEN": "ghs_token",
        "GITHUB_REPOSITORY": "acme/shop",
        "GITHUB_REF": "refs/pull/12/merge",
        "PREVIEW_DB": "postgres://preview",
    }

    config = proof.parse_config(
        [
            "--target-id", TARGET_ID,
            "--preview-url", "https://pr-12.preview.example.test",
            "--scenario-id", SCENARIO_ID,
            "--marker-path", "/__qa/build",
            "--marker-text", "build-12",
            "--overlay", "DATABASE_URL=@PREVIEW_DB",
            "--post-github",
        ],
        environ,
    )  # fmt: skip

    assert config.commit == "0123456789abcdef"
    assert config.github is not None
    assert config.github.pull_number == 12
    assert config.github.repository == "acme/shop"
    assert config.github.api_url == "https://api.github.com"
    assert config.marker == proof.Marker(path="/__qa/build", expected_text="build-12")
    assert config.overlay == {"DATABASE_URL": "postgres://preview"}


def parse(extra: list[str], environ: dict[str, str] | None = None) -> Any:
    return proof.parse_config(
        [
            "--target-id", TARGET_ID,
            "--preview-url", "https://pr-1.preview.example.test",
            "--commit", COMMIT,
            *extra,
        ],
        BASE_ENVIRON if environ is None else environ,
    )  # fmt: skip


@pytest.mark.parametrize(
    "extra",
    [
        [],
        ["--scenario-id", "not-a-uuid"],
        ["--scenario-id", SCENARIO_ID, "--marker-path", "/x"],
        ["--scenario-id", SCENARIO_ID, "--marker-text", "x"],
        ["--scenario-id", SCENARIO_ID, "--marker-path", "no-slash", "--marker-text", "x"],
        ["--scenario-id", SCENARIO_ID, "--max-minutes", "0"],
        ["--scenario-id", SCENARIO_ID, "--post-github"],
    ],
)
def test_config_rejects_bad_arguments(extra: list[str]) -> None:
    with pytest.raises(proof.ProofError):
        parse(extra)


def test_pull_request_number_comes_from_the_argument_or_the_ref() -> None:
    assert proof.parse_pull_number("7", None) == 7
    assert proof.parse_pull_number(None, "refs/pull/5/head") == 5
    for explicit, ref in (("abc", None), ("0", None), (None, "refs/heads/main"), (None, None)):
        with pytest.raises(proof.ProofError):
            proof.parse_pull_number(explicit, ref)


@pytest.mark.parametrize(
    "url", ["https://pr.test/path", "ftp://pr.test", "https://user@pr.test", "pr.test", "https://"]
)
def test_config_rejects_a_preview_url_that_is_not_an_origin(url: str) -> None:
    with pytest.raises(proof.ProofError):
        proof.parse_preview_url(url)


def test_missing_required_argument_exits_with_three() -> None:
    with pytest.raises(SystemExit) as caught:
        proof.parse_config(["--scenario-id", SCENARIO_ID], BASE_ENVIRON)

    assert caught.value.code == proof.EXIT_ERROR


def test_main_reports_a_bad_configuration_with_exit_three(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = proof.main(
        ["--target-id", TARGET_ID, "--preview-url", "https://p.test", "--commit", COMMIT],
        BASE_ENVIRON,
    )

    assert code == proof.EXIT_ERROR
    assert "name at least one --scenario-id or --finding-id" in capsys.readouterr().err


def test_preview_run_body_carries_the_override_the_marker_and_the_overlay() -> None:
    config = parse(
        [
            "--scenario-id", SCENARIO_ID,
            "--marker-path", "/m",
            "--marker-text", "t",
            "--overlay", "A=1",
        ]
    )  # fmt: skip

    before = proof.run_body(config, [SCENARIO_ID], preview=False)
    after = proof.run_body(config, [SCENARIO_ID], preview=True)

    assert before == {"target_id": TARGET_ID, "scenario_ids": [SCENARIO_ID]}
    assert after == {
        "target_id": TARGET_ID,
        "scenario_ids": [SCENARIO_ID],
        "base_url_override": "https://pr-1.preview.example.test",
        "commit_sha": COMMIT,
        "marker": {"path": "/m", "expected_text": "t"},
        "environment_overlay": {"A": "1"},
    }


class FakeClient:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str]] = []

    def send(self, method: str, path: str, deadline: float, **kwargs: Any) -> Any:
        self.calls.append((method, path))
        return self.answers[f"{method} {path}"]


def test_scenarios_of_findings_are_resolved_and_deduplicated() -> None:
    config = parse(["--scenario-id", SCENARIO_ID, "--finding-id", FINDING_ID])
    finding = {"id": FINDING_ID, "target_id": TARGET_ID, "scenario_id": SCENARIO_ID}
    client = FakeClient({f"GET /api/v1/findings/{FINDING_ID}": finding})

    scenario_ids, findings = proof.resolve_scenarios(client, config, 0.0)

    assert scenario_ids == [SCENARIO_ID]
    assert findings == [finding]


def test_finding_of_another_target_or_without_scenario_is_refused() -> None:
    config = parse(["--finding-id", FINDING_ID])
    path = f"GET /api/v1/findings/{FINDING_ID}"
    other_target = {"id": FINDING_ID, "target_id": OTHER_SCENARIO_ID, "scenario_id": SCENARIO_ID}
    no_scenario = {"id": FINDING_ID, "target_id": TARGET_ID, "scenario_id": None}

    with pytest.raises(proof.ProofError, match="another target"):
        proof.resolve_scenarios(FakeClient({path: other_target}), config, 0.0)
    with pytest.raises(proof.ProofError, match="no scenario"):
        proof.resolve_scenarios(FakeClient({path: no_scenario}), config, 0.0)
