import importlib.util
import sys
from types import ModuleType
from typing import Any

import pytest

from tests.support import API_ROOT

SCRIPT_PATH = API_ROOT.parent / "deploy" / "ci" / "affected_run.py"
TARGET_ID = "5f0c2d6e-7c36-4f0a-9d53-2f1a3b0c7e11"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
ENVIRONMENT = {"TESSA_API_URL": "https://tessa.example.test/", "TESSA_SERVICE_KEY": "service-key-1"}


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("affected_run_script", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load_script()


def config(*extra: str, environ: dict[str, str] | None = None) -> Any:
    argv = [
        "--target-id",
        TARGET_ID,
        "--preview-url",
        "https://pr-7.preview.example.test/",
        "--commit",
        COMMIT,
        *extra,
    ]
    return script.parse_config(argv, ENVIRONMENT if environ is None else environ)


def test_name_status_gives_every_changed_path_once_with_both_sides_of_a_rename() -> None:
    output = "\0".join(
        [
            "M",
            "app/rooms.py",
            "A",
            "app/new.py",
            "D",
            "app/gone.py",
            "R087",
            "app/old_name.py",
            "app/new_name.py",
            "C100",
            "app/source.py",
            "app/copy.py",
            "M",
            "app/rooms.py",
            "",
        ]
    )
    assert script.changed_paths_of(output) == [
        "app/rooms.py",
        "app/new.py",
        "app/gone.py",
        "app/old_name.py",
        "app/new_name.py",
        "app/source.py",
        "app/copy.py",
    ]


def test_an_empty_diff_has_no_paths() -> None:
    assert script.changed_paths_of("") == []


def test_paths_with_spaces_and_unusual_characters_are_kept_as_they_are() -> None:
    output = "M\0docs/my file.md\0M\0src/café.py\0"
    assert script.changed_paths_of(output) == ["docs/my file.md", "src/café.py"]


def test_paths_the_api_would_refuse_are_counted_and_left_out() -> None:
    usable, dropped = script.usable_paths(["a.py", "", "x" * 501, "b\nc.py", "d" * 500])
    assert usable == ["a.py", "d" * 500]
    assert dropped == 3


def test_scenarios_are_started_in_batches_of_at_most_fifty() -> None:
    ids = [f"id-{index}" for index in range(120)]
    batches = script.scenario_batches(ids)
    assert [len(batch) for batch in batches] == [50, 50, 20]
    assert [item for batch in batches for item in batch] == ids
    assert script.scenario_batches([]) == []


def test_the_run_body_aims_at_the_preview_with_the_commit() -> None:
    body = script.run_body(config(), ["s1", "s2"])
    assert body == {
        "target_id": TARGET_ID,
        "scenario_ids": ["s1", "s2"],
        "base_url_override": "https://pr-7.preview.example.test",
        "commit_sha": COMMIT,
    }


def test_the_run_body_carries_the_marker_and_the_overlay_when_given() -> None:
    body = script.run_body(
        config(
            "--marker-path",
            "/__qa/build",
            "--marker-text",
            COMMIT,
            "--overlay",
            "DATABASE_URL=@PREVIEW_DATABASE_URL",
            environ={**ENVIRONMENT, "PREVIEW_DATABASE_URL": "postgres://preview.example.test/app"},
        ),
        ["s1"],
    )
    assert body["marker"] == {"path": "/__qa/build", "expected_text": COMMIT}
    assert body["environment_overlay"] == {"DATABASE_URL": "postgres://preview.example.test/app"}


def test_the_idempotency_key_is_stable_for_the_same_commit_and_scenarios() -> None:
    first = script.idempotency_key_of(COMMIT, ["a", "b"], 1)
    assert first == script.idempotency_key_of(COMMIT, ["a", "b"], 1)
    assert first != script.idempotency_key_of(COMMIT, ["a", "c"], 1)
    assert first != script.idempotency_key_of(COMMIT, ["a", "b"], 2)
    assert first.startswith("affected-0123456789-1-")
    assert 8 <= len(first) <= 128


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        ([], 0),
        ([0, 0], 0),
        ([0, 2], 2),
        ([2, 3], 3),
        ([0, 3, 1], 1),
        ([1, 2, 3], 1),
    ],
)
def test_the_worst_batch_decides_the_exit_code(codes: list[int], expected: int) -> None:
    assert script.combined_exit_code(codes) == expected


@pytest.mark.parametrize(
    ("status", "counters", "expected"),
    [
        ("completed", {"pass": 4}, 0),
        ("completed", {"pass": 3, "fail": 1}, 1),
        ("completed", {"pass": 3, "flaky": 1}, 1),
        ("failed", {"pass": 3}, 1),
        ("completed", {"pass": 3, "uncertain": 1}, 2),
        ("budget_exceeded", {"pass": 3}, 2),
        ("completed", {}, 2),
        ("canceled", {"pass": 3}, 3),
    ],
)
def test_the_counters_give_the_exit_code_when_there_is_no_gate_decision(
    status: str, counters: dict[str, int], expected: int
) -> None:
    assert script.counter_exit_code({"status": status, "counters": counters}) == expected


@pytest.mark.parametrize("code", [0, 1, 2])
def test_a_gate_decision_gives_its_own_exit_code(code: int) -> None:
    assert script.decision_exit_code({"exit_code": code}) == code


@pytest.mark.parametrize("value", [3, -1, True, "1", None])
def test_an_invalid_gate_exit_code_is_an_error(value: Any) -> None:
    with pytest.raises(script.AffectedError):
        script.decision_exit_code({"exit_code": value})


def test_the_mapping_is_printed_with_its_features_and_unmapped_files() -> None:
    lines = script.impact_lines(
        {
            "note": "2 features touched, 3 accepted scenarios found, 3 selected",
            "features": [
                {"feature_id": "billing.invoices", "matched_paths": ["a.py"]},
                {"feature_id": "rooms.list", "matched_paths": ["b.py", "c.py"]},
            ],
            "unmapped_paths": ["docs/readme.md"],
            "unscoped_reason": None,
        }
    )
    assert lines == [
        "mapping: 2 features touched, 3 accepted scenarios found, 3 selected",
        "  - billing.invoices: 1 changed file",
        "  - rooms.list: 2 changed files",
        "  1 changed file(s) belong to no feature",
    ]


def test_an_unscoped_mapping_says_why() -> None:
    lines = script.impact_lines(
        {"note": "n", "features": [], "unmapped_paths": [], "unscoped_reason": "No code patterns"}
    )
    assert lines[-1] == "  unscoped: No code patterns"


def test_control_characters_in_api_text_cannot_start_a_line() -> None:
    lines = script.decision_lines(
        {"status": "fail", "summary": "s\n::error::x", "blocked": [{"title": "t\r\nnext"}]}
    )
    assert lines == ["gate: fail: s ::error::x", "Blocked (1)", "  - t next"]


def test_a_valid_command_line_gives_a_config() -> None:
    parsed = config("--limit", "200", "--fail-on-empty", "--base", "origin/main")
    assert parsed.api_url == "https://tessa.example.test"
    assert parsed.preview_url == "https://pr-7.preview.example.test"
    assert parsed.commit == COMMIT
    assert parsed.limit == 200
    assert parsed.base_ref == "origin/main"
    assert parsed.fail_on_empty is True
    assert parsed.marker is None


def test_the_base_comes_from_the_environment_or_the_pull_request_target_branch() -> None:
    assert config(environ={**ENVIRONMENT, "TESSA_BASE_REF": "origin/develop"}).base_ref == (
        "origin/develop"
    )
    assert config(environ={**ENVIRONMENT, "GITHUB_BASE_REF": "main"}).base_ref == "origin/main"
    assert config().base_ref is None


@pytest.mark.parametrize(
    "extra",
    [
        ["--limit", "0"],
        ["--limit", "201"],
        ["--base=--output=/tmp/x"],
        ["--base", "main; rm -rf"],
        ["--marker-path", "/x"],
        ["--overlay", "lowercase-name=1"],
        ["--overlay", "DATABASE_URL=@NOT_SET_ANYWHERE"],
        ["--max-minutes", "0"],
    ],
)
def test_bad_arguments_are_refused(extra: list[str]) -> None:
    with pytest.raises(script.AffectedError):
        config(*extra)


def test_the_preview_must_be_an_origin_and_the_key_must_be_set() -> None:
    with pytest.raises(script.AffectedError):
        script.parse_config(
            ["--target-id", TARGET_ID, "--preview-url", "https://x.test/path", "--commit", COMMIT],
            ENVIRONMENT,
        )
    with pytest.raises(script.AffectedError):
        config(environ={"TESSA_API_URL": "https://tessa.example.test"})
