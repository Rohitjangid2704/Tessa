import json
from collections.abc import Mapping
from pathlib import Path
from typing import NoReturn

import pytest

import tessa_worker.cli.main as cli_main
from tessa_worker.cli.main import main
from tessa_worker.cli.runner import RunOptions
from tessa_worker.engine.local_report import LocalRun
from tessa_worker.verdicts import fail_verdict, pass_verdict
from tests.cli.test_bundle_loader import SCENARIO_PATH, scenario, write, write_bundle
from tests.cli.test_runner import run_of

BASE_URL = "http://127.0.0.1:9"


def test_no_arguments_is_an_error_with_exit_code_3(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 3
    assert "usage" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["bogus"],
        ["validate"],
        ["run", "tessa"],
        ["run", "tessa", "--base-url", BASE_URL, "--k", "0"],
        ["run", "tessa", "--base-url", BASE_URL, "--k", "many"],
        ["run", "tessa", "--base-url", BASE_URL, "--timeout", "-5"],
    ],
)
def test_a_usage_error_exits_with_3_not_2(argv: list[str]) -> None:
    assert main(argv) == 3


def test_help_exits_with_0(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "exit codes" in capsys.readouterr().out


def test_a_valid_bundle_validates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = write_bundle(tmp_path)
    assert main(["validate", str(root)]) == 0
    output = capsys.readouterr().out
    assert "scenario notes-list" in output
    assert "valid: 1 scenario(s)" in output


def test_validate_prints_one_json_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_bundle(tmp_path)
    assert main(["validate", str(root), "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert set(document) == {"valid", "errors", "warnings", "scenarios", "missing_env"}
    assert document["valid"] is True
    assert document["errors"] == []
    assert document["missing_env"] == []
    assert document["scenarios"][0]["key"] == "notes-list"
    assert document["scenarios"][0]["file"] == SCENARIO_PATH


def test_an_invalid_scenario_is_reported_with_its_file_and_exits_with_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_bundle(tmp_path)
    write(root, "scenarios/notes.read.list/broken.yaml", scenario("notes-broken", role="ghost"))
    assert main(["validate", str(root)]) == 3
    output = capsys.readouterr().out
    assert "scenarios/notes.read.list/broken.yaml" in output
    assert "not valid" in output


def test_a_missing_folder_exits_with_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", str(tmp_path / "nothing")]) == 3
    assert "is not a folder" in capsys.readouterr().out


def test_validate_with_an_env_file_names_the_missing_values_and_never_a_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_bundle(tmp_path)
    monkeypatch.delenv("NOTES_BASE_URL", raising=False)
    env_file = tmp_path / "local.env"
    env_file.write_text("# nothing is set here\n", encoding="utf-8")
    assert main(["validate", str(root), "--env-file", str(env_file), "--json"]) == 3
    document = json.loads(capsys.readouterr().out)
    assert document["valid"] is False
    assert document["missing_env"] == ["NOTES_BASE_URL"]


def test_validate_with_a_complete_env_file_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_bundle(tmp_path)
    monkeypatch.delenv("NOTES_BASE_URL", raising=False)
    env_file = tmp_path / "local.env"
    env_file.write_text("NOTES_BASE_URL=http://localhost:8080\n", encoding="utf-8")
    assert main(["validate", str(root), "--env-file", str(env_file), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["missing_env"] == []


def test_run_on_a_missing_folder_exits_with_3_and_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", str(tmp_path / "nothing"), "--base-url", BASE_URL]) == 3
    lines = capsys.readouterr().err.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("tessa: ")


def test_run_with_an_unknown_scenario_key_exits_with_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_bundle(tmp_path)
    argv = ["run", str(root), "--base-url", BASE_URL, "--scenario", "ghost"]
    argv += ["--out", str(tmp_path / "results")]
    assert main(argv) == 3
    assert "ghost" in capsys.readouterr().err
    assert not (tmp_path / "results").exists()


def test_run_hands_its_options_to_the_runner_and_returns_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[RunOptions] = []

    def fake_run_local(
        options: RunOptions, process_env: Mapping[str, str], on_outcome: object = None
    ) -> LocalRun:
        seen.append(options)
        return run_of(pass_verdict(), fail_verdict("step 1 did not complete"))

    monkeypatch.setattr(cli_main, "run_local", fake_run_local)
    argv = ["run", "tessa", "--base-url", BASE_URL, "--env-file", "ci.env", "--out", "out"]
    argv += ["--k", "3", "--role", "staff", "--timeout", "20", "--no-seed"]
    argv += ["--scenario", "a", "--scenario", "b"]
    assert main(argv) == 1
    options = seen[0]
    assert options.path == Path("tessa")
    assert options.base_url == BASE_URL
    assert options.env_file == Path("ci.env")
    assert options.out_dir == Path("out")
    assert (options.k, options.role, options.timeout_seconds) == (3, "staff", 20)
    assert options.scenario_keys == ("a", "b")
    assert options.seed is False
    assert "2 scenario(s): 1 pass, 1 fail" in capsys.readouterr().out


def test_a_crash_exits_with_3_and_does_not_print_its_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def crash(*arguments: object, **keywords: object) -> NoReturn:
        raise ValueError("value-that-must-not-be-printed")

    monkeypatch.setattr(cli_main, "run_local", crash)
    assert main(["run", "tessa", "--base-url", BASE_URL]) == 3
    error = capsys.readouterr().err
    assert "ValueError" in error
    assert "value-that-must-not-be-printed" not in error
    assert "Traceback" not in error


def test_the_debug_variable_prints_the_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def crash(*arguments: object, **keywords: object) -> NoReturn:
        raise ValueError("boom")

    monkeypatch.setattr(cli_main, "run_local", crash)
    monkeypatch.setenv("TESSA_DEBUG", "1")
    assert main(["run", "tessa", "--base-url", BASE_URL]) == 3
    assert "Traceback" in capsys.readouterr().err
