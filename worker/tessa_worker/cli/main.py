"""The `tessa` command: `tessa validate` and `tessa run`.

Exit codes: 0 every scenario passed, 1 a scenario failed, 2 nothing failed but a scenario is
uncertain, flaky or skipped, 3 an error (bad arguments, an invalid bundle, missing environment
values, a failed seed, a crash). Set TESSA_DEBUG to get the traceback of a crash.
"""

import argparse
import io
import json
import os
import sys
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from tessa_worker.cli.bundle_loader import BundleLoadError, LocalBundle, load_bundle
from tessa_worker.cli.local_env import LocalEnvironmentError, load_local_environment
from tessa_worker.cli.runner import (
    DEFAULT_OUT_DIR,
    EXIT_ERROR,
    EXIT_PASS,
    RunnerError,
    RunOptions,
    exit_code_of,
    outcome_line,
    run_local,
    summary_lines,
)
from tessa_worker.engine.local_report import ScenarioOutcome

DEBUG_VARIABLE = "TESSA_DEBUG"
EXIT_CODES_HELP = (
    "exit codes: 0 every scenario passed, 1 a scenario failed, 2 nothing failed but a scenario is "
    "uncertain, flaky or skipped, 3 error"
)


class CliArgumentParser(argparse.ArgumentParser):
    """An argument parser whose usage errors end with exit code 3, not argparse's 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


def positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("it must be 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = CliArgumentParser(
        prog="tessa",
        description="Run a Tessa bundle (the tessa/ folder) without the Tessa platform.",
        epilog=EXIT_CODES_HELP,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    validate = commands.add_parser(
        "validate", help="check a bundle", description="Check a bundle the way an upload does."
    )
    validate.add_argument("path", type=Path, help="the tessa/ folder or its parent folder")
    validate.add_argument(
        "--env-file",
        type=Path,
        help="also check that this file and the environment hold the required values",
    )
    validate.add_argument("--json", action="store_true", dest="as_json", help="print JSON")

    run = commands.add_parser(
        "run",
        help="run the scenarios of a bundle against a URL",
        description="Run the scenarios of a bundle against a running app.",
        epilog=EXIT_CODES_HELP,
    )
    run.add_argument("path", type=Path, help="the tessa/ folder or its parent folder")
    run.add_argument(
        "--base-url", required=True, help="where the app runs, for example http://localhost:3000"
    )
    run.add_argument("--env-file", type=Path, help="file with NAME=value lines")
    run.add_argument(
        "--out",
        type=Path,
        default=Path(DEFAULT_OUT_DIR),
        help="results folder (default: %(default)s)",
    )
    run.add_argument(
        "--k", type=positive_int, default=1, help="attempts per scenario (default: %(default)s)"
    )
    run.add_argument("--role", help="run only the scenarios of this role")
    run.add_argument(
        "--scenario",
        action="append",
        dest="scenarios",
        metavar="KEY",
        help="run only the scenario with this key; repeat for more",
    )
    run.add_argument(
        "--timeout",
        type=positive_int,
        metavar="SECONDS",
        help="time limit of a scenario, instead of its own",
    )
    run.add_argument("--no-seed", action="store_true", help="do not reset the seed first")
    return parser


@dataclass(frozen=True, slots=True)
class ValidationReport:
    root: str | None
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    scenarios: tuple[dict[str, str | None], ...]
    missing_env: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return not self.errors and not self.missing_env


def scenario_summary(bundle: LocalBundle) -> tuple[dict[str, str | None], ...]:
    return tuple(
        {
            "key": scenario.key,
            "title": scenario.title,
            "feature_id": scenario.feature_id,
            "family": scenario.family,
            "role": scenario.role,
            "interface_id": scenario.interface_id,
            "file": scenario.file,
        }
        for scenario in bundle.scenarios
    )


def environment_findings(
    bundle: LocalBundle, env_file: Path, process_env: Mapping[str, str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The names of missing required values, and other problems; never a value."""
    try:
        load_local_environment(
            manifest=bundle.manifest, env_file=env_file, process_env=process_env, base_url=None
        )
    except LocalEnvironmentError as error:
        if error.missing or error.invalid:
            invalid = tuple(f"invalid environment value {item}" for item in error.invalid)
            return error.missing, invalid
        return (), (str(error),)
    return (), ()


def validate_path(
    path: Path, env_file: Path | None, process_env: Mapping[str, str]
) -> ValidationReport:
    try:
        bundle = load_bundle(path)
    except BundleLoadError as error:
        return ValidationReport(None, (str(error), *error.problems), (), (), ())
    missing: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    if env_file is not None:
        missing, problems = environment_findings(bundle, env_file, process_env)
    return ValidationReport(
        root=str(bundle.root),
        errors=(*bundle.errors, *problems),
        warnings=bundle.warnings,
        scenarios=scenario_summary(bundle),
        missing_env=missing,
    )


def validation_document(report: ValidationReport) -> dict[str, Any]:
    return {
        "valid": report.valid,
        "errors": list(report.errors),
        "warnings": list(report.warnings),
        "scenarios": list(report.scenarios),
        "missing_env": list(report.missing_env),
    }


def validation_lines(report: ValidationReport) -> list[str]:
    lines: list[str] = []
    if report.root is not None:
        lines.append(f"bundle: {report.root}")
    lines.extend(
        f"scenario {item['key']}: {item['title']} [{item['role']}/{item['interface_id']}]"
        f" ({item['file']})"
        for item in report.scenarios
    )
    lines.extend(f"error: {text}" for text in report.errors)
    lines.extend(f"warning: {text}" for text in report.warnings)
    if report.missing_env:
        lines.append(f"missing environment values: {', '.join(report.missing_env)}")
    if report.valid:
        lines.append(f"valid: {len(report.scenarios)} scenario(s)")
    else:
        count = len(report.errors) + (1 if report.missing_env else 0)
        lines.append(f"not valid: {count} problem(s)")
    return lines


def validate_command(arguments: argparse.Namespace) -> int:
    report = validate_path(arguments.path, arguments.env_file, os.environ)
    if arguments.as_json:
        print(json.dumps(validation_document(report), indent=2, ensure_ascii=False))
    else:
        for line in validation_lines(report):
            print(line)
    return EXIT_PASS if report.valid else EXIT_ERROR


def print_outcome(outcome: ScenarioOutcome) -> None:
    print(outcome_line(outcome), flush=True)


def run_command(arguments: argparse.Namespace) -> int:
    options = RunOptions(
        path=arguments.path,
        base_url=arguments.base_url,
        env_file=arguments.env_file,
        out_dir=arguments.out,
        k=arguments.k,
        role=arguments.role,
        scenario_keys=tuple(arguments.scenarios or ()),
        timeout_seconds=arguments.timeout,
        seed=not arguments.no_seed,
    )
    run = run_local(options, os.environ, on_outcome=print_outcome)
    for line in summary_lines(run, options.out_dir):
        print(line, flush=True)
    return exit_code_of(run)


def tolerate_any_text() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")


def exit_status_of(request: SystemExit) -> int:
    code = request.code
    if code is None:
        return EXIT_PASS
    return code if isinstance(code, int) else EXIT_ERROR


def main(argv: Sequence[str] | None = None) -> int:
    tolerate_any_text()
    try:
        arguments = build_parser().parse_args(argv)
    except SystemExit as request:
        return exit_status_of(request)
    try:
        if arguments.command == "validate":
            return validate_command(arguments)
        return run_command(arguments)
    except RunnerError as error:
        print(f"tessa: {error}", file=sys.stderr)
        for line in error.details:
            print(f"  {line}", file=sys.stderr)
    except KeyboardInterrupt:
        print("tessa: interrupted", file=sys.stderr)
    except Exception as error:
        if os.environ.get(DEBUG_VARIABLE):
            traceback.print_exc()
        print(
            f"tessa: unexpected {type(error).__name__}; set {DEBUG_VARIABLE}=1 for the traceback",
            file=sys.stderr,
        )
    return EXIT_ERROR
