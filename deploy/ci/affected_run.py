#!/usr/bin/env python3
import argparse
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNCERTAIN = 2
EXIT_ERROR = 3

API_URL_ENV = "TESSA_API_URL"
SERVICE_KEY_ENV = "TESSA_SERVICE_KEY"
REPORT_BASE_URL_ENV = "TESSA_REPORT_BASE_URL"
BASE_REF_ENV = "TESSA_BASE_REF"
GITHUB_BASE_REF_ENV = "GITHUB_BASE_REF"
COMMIT_ENVS = ("GITHUB_SHA", "CI_COMMIT_SHA")

SERVICE_KEY_HEADER = "X-Service-Key"
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_MAX_LENGTH = 128
IMPACT_PATH = "/api/v1/targets/{target_id}/impact"
RUNS_PATH = "/api/v1/runs"
RUN_PATH = "/api/v1/runs/{run_id}"
GATE_PATH = "/api/v1/runs/{run_id}/gate"
HTTP_NOT_FOUND = 404

MAX_PATHS = 2000
MAX_PATH_CHARS = 500
DEFAULT_LIMIT = 40
MAX_LIMIT = 200
SUBSET_MAX_SCENARIOS = 50
SHORT_COMMIT_LENGTH = 10
GIT_TIMEOUT_SECONDS = 60.0

PREVIEW_URL_PATTERN = re.compile(r"^https?://[^/\s@?#]+$")
PREVIEW_URL_MAX_LENGTH = 500
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,64}$")
REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}^~-]{0,199}$")
MARKER_PATH_PATTERN = re.compile(r"^/([^/\s\\][^\s\\]*)?$")
MARKER_PATH_MAX_LENGTH = 200
MARKER_TEXT_MAX_LENGTH = 200
OVERLAY_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
OVERLAY_MAX_ENTRIES = 50
OVERLAY_VALUE_MAX_LENGTH = 4000
OVERLAY_REDACT_MIN_LENGTH = 6
REPORT_URL_PATTERN = re.compile(r"^https?://[^/\s]+(/\S*)?$")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
ITEM_TEXT_LIMIT = 300
DECISION_SECTIONS = (
    ("blocked", "Blocked"),
    ("advisory", "Advisory"),
    ("waived", "Waived"),
    ("shadowed", "In shadow"),
    ("uncertain", "Uncertain"),
)
DECISION_EXIT_CODES = frozenset({EXIT_PASS, EXIT_FAIL, EXIT_UNCERTAIN})

TERMINAL_STATUSES = frozenset({"completed", "failed", "canceled", "budget_exceeded"})
RETRYABLE_HTTP_STATUSES = frozenset({408, 429, 502, 503, 504})
REQUEST_TIMEOUT_SECONDS = 20.0
REQUEST_ATTEMPTS = 4
RETRY_DELAY_SECONDS = 2.0
CONSECUTIVE_POLL_FAILURES_ALLOWED = 5
DEFAULT_MAX_MINUTES = 30.0
MAX_MINUTES_CEILING = 240.0
DEFAULT_POLL_SECONDS = 5.0
POLL_SECONDS_FLOOR = 1.0
POLL_SECONDS_CEILING = 60.0
ERROR_TEXT_LIMIT = 300


class AffectedError(Exception):
    pass


class AffectedHttpError(AffectedError):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class AffectedArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


@dataclass(frozen=True, slots=True)
class Marker:
    path: str
    expected_text: str


@dataclass(frozen=True, slots=True)
class AffectedConfig:
    api_url: str
    service_key: str
    target_id: str
    preview_url: str
    commit: str
    base_ref: str | None
    limit: int
    marker: Marker | None
    overlay: Mapping[str, str]
    fail_on_empty: bool
    max_seconds: float
    poll_seconds: float
    report_base_url: str | None


def build_parser() -> argparse.ArgumentParser:
    parser = AffectedArgumentParser(
        description=(
            "Map the files a pull request changed to Tessa features and run only their accepted "
            "scenarios on the preview of the pull request"
        ),
        epilog=(
            f"Reads {API_URL_ENV}, {SERVICE_KEY_ENV} (environment only) and "
            f"{REPORT_BASE_URL_ENV}. Needs git and a checkout with the history of the base "
            "branch (fetch-depth 0). Exit codes, as in commit_gate.py: 0 pass, 1 fail, "
            "2 uncertain, 3 usage, timeout or transport error."
        ),
    )
    parser.add_argument("--api-url", help=f"base URL of the Tessa API (or {API_URL_ENV})")
    parser.add_argument("--target-id", required=True, help="the shared target of the scenarios")
    parser.add_argument(
        "--preview-url", required=True, help="origin of the preview, for example https://pr-7.x.io"
    )
    parser.add_argument(
        "--commit", help="commit that the preview was built from (or GITHUB_SHA, CI_COMMIT_SHA)"
    )
    parser.add_argument(
        "--base",
        help=f"base branch or commit to diff against, such as origin/main (or {BASE_REF_ENV}, or "
        f"origin/ plus {GITHUB_BASE_REF_ENV}, or the origin HEAD)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"most scenarios to run, 1 to {MAX_LIMIT}, smoke scenarios first",
    )
    parser.add_argument("--marker-path", help="path of the route that names the deployed build")
    parser.add_argument("--marker-text", help="text that the marker route must contain")
    parser.add_argument(
        "--overlay",
        action="append",
        default=[],
        help="NAME=VALUE for the preview only; NAME=@ENVVAR reads the value from the environment",
    )
    parser.add_argument(
        "--fail-on-empty",
        action="store_true",
        help="exit 2 instead of 0 when no scenario belongs to the change",
    )
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=DEFAULT_MAX_MINUTES,
        help="hard limit for all runs together, in minutes",
    )
    parser.add_argument(
        "--poll-seconds", type=float, default=DEFAULT_POLL_SECONDS, help="seconds between polls"
    )
    parser.add_argument(
        "--report-base-url",
        help=f"base URL of the Tessa web app for the run links (or {REPORT_BASE_URL_ENV})",
    )
    return parser


def first_present(*values: str | None) -> str | None:
    return next((value.strip() for value in values if value and value.strip()), None)


def parse_api_url(raw: str | None) -> str:
    if raw is None:
        raise AffectedError(f"the API address is missing: pass --api-url or set {API_URL_ENV}")
    cleaned = raw.rstrip("/")
    if not REPORT_URL_PATTERN.match(cleaned):
        raise AffectedError("the API address must be an http or https URL")
    return cleaned


def parse_service_key(raw: str | None) -> str:
    key = first_present(raw)
    if key is None:
        raise AffectedError(f"the service key is missing: set {SERVICE_KEY_ENV}")
    if not (key.isascii() and key.isprintable()):
        raise AffectedError(f"{SERVICE_KEY_ENV} holds characters that cannot be sent in a header")
    return key


def parse_uuid(raw: str, what: str) -> str:
    try:
        return str(uuid.UUID(raw.strip()))
    except ValueError:
        raise AffectedError(f"{what} is not a UUID") from None


def parse_bounded(value: float, name: str, low: float, high: float) -> float:
    if not low <= value <= high:
        raise AffectedError(f"{name} must be between {low:g} and {high:g}")
    return value


def parse_preview_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    if len(cleaned) > PREVIEW_URL_MAX_LENGTH or not PREVIEW_URL_PATTERN.match(cleaned):
        raise AffectedError(
            "--preview-url must be an http or https origin without a path, such as "
            "https://pr-7.preview.example.test"
        )
    return cleaned


def parse_commit(raw: str | None) -> str:
    if raw is None:
        raise AffectedError("the commit is missing: pass --commit")
    commit = raw.strip().lower()
    if not COMMIT_PATTERN.match(commit):
        raise AffectedError("--commit must be a hexadecimal commit id of 7 to 64 characters")
    return commit


def parse_base_ref(explicit: str | None, environ: Mapping[str, str]) -> str | None:
    chosen = first_present(explicit, environ.get(BASE_REF_ENV))
    if chosen is None:
        branch = first_present(environ.get(GITHUB_BASE_REF_ENV))
        chosen = None if branch is None else f"origin/{branch}"
    if chosen is not None and (chosen.startswith("-") or not REF_PATTERN.match(chosen)):
        raise AffectedError("--base must be a branch or commit name")
    return chosen


def parse_marker(path: str | None, text: str | None) -> Marker | None:
    if path is None and text is None:
        return None
    if path is None or text is None:
        raise AffectedError("--marker-path and --marker-text go together")
    if len(path) > MARKER_PATH_MAX_LENGTH or not MARKER_PATH_PATTERN.match(path):
        raise AffectedError("--marker-path must start with a single slash and hold no spaces")
    if not 1 <= len(text) <= MARKER_TEXT_MAX_LENGTH:
        raise AffectedError(f"--marker-text must have 1 to {MARKER_TEXT_MAX_LENGTH} characters")
    return Marker(path=path, expected_text=text)


def parse_overlay(items: Sequence[str], environ: Mapping[str, str]) -> dict[str, str]:
    if len(items) > OVERLAY_MAX_ENTRIES:
        raise AffectedError(f"--overlay can be given at most {OVERLAY_MAX_ENTRIES} times")
    overlay: dict[str, str] = {}
    for item in items:
        name, separator, raw_value = item.partition("=")
        if not separator or not OVERLAY_NAME_PATTERN.match(name):
            raise AffectedError(f"--overlay needs NAME=VALUE or NAME=@ENVVAR: {clean_text(name)}")
        if name in overlay:
            raise AffectedError(f"--overlay names {name} twice")
        value = raw_value
        if raw_value.startswith("@"):
            source = raw_value[1:]
            if not OVERLAY_NAME_PATTERN.match(source):
                raise AffectedError(f"--overlay {name} names an invalid environment variable")
            value = environ.get(source, "")
            if not value:
                raise AffectedError(f"--overlay {name} reads {source}, which is not set or empty")
        if len(value) > OVERLAY_VALUE_MAX_LENGTH:
            raise AffectedError(f"--overlay {name} is longer than {OVERLAY_VALUE_MAX_LENGTH}")
        overlay[name] = value
    return overlay


def parse_config(argv: Sequence[str] | None, environ: Mapping[str, str]) -> AffectedConfig:
    arguments = build_parser().parse_args(argv)
    report_base_url = first_present(arguments.report_base_url, environ.get(REPORT_BASE_URL_ENV))
    if report_base_url is not None and not REPORT_URL_PATTERN.match(report_base_url.rstrip("/")):
        raise AffectedError("the report base URL must be an http or https URL")
    return AffectedConfig(
        api_url=parse_api_url(first_present(arguments.api_url, environ.get(API_URL_ENV))),
        service_key=parse_service_key(environ.get(SERVICE_KEY_ENV)),
        target_id=parse_uuid(arguments.target_id, "--target-id"),
        preview_url=parse_preview_url(arguments.preview_url),
        commit=parse_commit(
            first_present(arguments.commit, *(environ.get(name) for name in COMMIT_ENVS))
        ),
        base_ref=parse_base_ref(arguments.base, environ),
        limit=int(parse_bounded(arguments.limit, "--limit", 1, MAX_LIMIT)),
        marker=parse_marker(arguments.marker_path, arguments.marker_text),
        overlay=parse_overlay(arguments.overlay, environ),
        fail_on_empty=arguments.fail_on_empty,
        max_seconds=parse_bounded(arguments.max_minutes, "--max-minutes", 0.5, MAX_MINUTES_CEILING)
        * 60,
        poll_seconds=parse_bounded(
            arguments.poll_seconds, "--poll-seconds", POLL_SECONDS_FLOOR, POLL_SECONDS_CEILING
        ),
        report_base_url=None if report_base_url is None else report_base_url.rstrip("/"),
    )


def clean_text(value: object, limit: int = ITEM_TEXT_LIMIT) -> str:
    text = " ".join(CONTROL_CHARACTERS.sub(" ", str(value)).split())
    if len(text) > limit:
        return f"{text[: limit - 3]}..."
    return text


def log(message: str) -> None:
    print(f"affected run: {clean_text(message, ERROR_TEXT_LIMIT * 2)}", flush=True)


def run_git(arguments: Sequence[str]) -> str:
    try:
        completed = subprocess.run(
            ["git", *arguments],
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise AffectedError(f"git could not run: {type(error).__name__}") from None
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace")
        raise AffectedError(f"git {arguments[0]} failed: {clean_text(detail, ERROR_TEXT_LIMIT)}")
    return completed.stdout.decode("utf-8", errors="surrogateescape")


def default_base_ref() -> str:
    reference = run_git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"]).strip()
    if not REF_PATTERN.match(reference):
        raise AffectedError("the default branch of origin is unknown: pass --base")
    return reference


def changed_paths_of(name_status: str) -> list[str]:
    tokens = name_status.split("\0")
    paths: dict[str, None] = {}
    position = 0
    while position < len(tokens):
        status = tokens[position]
        position += 1
        if not status:
            continue
        count = 2 if status[0] in ("R", "C") else 1
        for path in tokens[position : position + count]:
            if path:
                paths.setdefault(path, None)
        position += count
    return list(paths)


def git_changed_paths(base_ref: str | None) -> list[str]:
    base = base_ref or default_base_ref()
    output = run_git(["diff", "--name-status", "-M", "-z", f"{base}...HEAD", "--"])
    return changed_paths_of(output)


def usable_paths(paths: Sequence[str]) -> tuple[list[str], int]:
    usable = [path for path in paths if 0 < len(path) <= MAX_PATH_CHARS and "\n" not in path]
    return usable, len(paths) - len(usable)


class JsonClient:
    def __init__(self, base_url: str, headers: Mapping[str, str], secrets: Sequence[str]) -> None:
        self.base_url = base_url
        self.headers = dict(headers)
        self.secrets = tuple(secret for secret in secrets if secret)
        self.opener = urllib.request.build_opener(NoRedirect)

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return text

    def describe_http_error(self, method: str, path: str, status: int, body: bytes) -> str:
        try:
            error = json.loads(body).get("error", {})
            detail = f"{error.get('code', '')}: {error.get('message', '')}".strip(": ")
        except (ValueError, AttributeError):
            detail = body[:ERROR_TEXT_LIMIT].decode("utf-8", errors="replace").strip()
        detail = clean_text(self.redact(detail), ERROR_TEXT_LIMIT)
        text = f"{method} {path} answered HTTP {status}"
        return f"{text} ({detail})" if detail else text

    def once(
        self, method: str, path: str, extra_headers: Mapping[str, str], body: object | None
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json", **self.headers, **extra_headers}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=data, method=method, headers=headers
        )
        with self.opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read())
        if not isinstance(payload, dict):
            raise AffectedError(f"{method} {path} did not answer with a JSON object")
        return payload

    def send(
        self,
        method: str,
        path: str,
        deadline: float,
        body: object | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        last_problem = "no answer"
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                return self.once(method, path, extra_headers or {}, body)
            except urllib.error.HTTPError as error:
                if error.code not in RETRYABLE_HTTP_STATUSES:
                    raise AffectedHttpError(
                        self.describe_http_error(method, path, error.code, error.read()),
                        error.code,
                    ) from None
                last_problem = f"HTTP {error.code}"
            except (OSError, http.client.HTTPException) as error:
                last_problem = type(error).__name__
            except ValueError:
                last_problem = "an answer that is not JSON"
            if attempt == REQUEST_ATTEMPTS or time.monotonic() + RETRY_DELAY_SECONDS >= deadline:
                break
            time.sleep(RETRY_DELAY_SECONDS)
        raise AffectedError(f"{method} {path} failed: {last_problem}")


def string_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def impact_lines(impact: Mapping[str, Any]) -> list[str]:
    features = [item for item in impact.get("features") or [] if isinstance(item, dict)]
    lines = [f"mapping: {clean_text(impact.get('note') or 'no note')}"]
    for feature in features:
        matched = string_list(feature.get("matched_paths"))
        lines.append(
            f"  - {clean_text(feature.get('feature_id'))}: {len(matched)} changed "
            f"file{'' if len(matched) == 1 else 's'}"
        )
    unmapped = string_list(impact.get("unmapped_paths"))
    if unmapped:
        lines.append(f"  {len(unmapped)} changed file(s) belong to no feature")
    reason = impact.get("unscoped_reason")
    if isinstance(reason, str) and reason:
        lines.append(f"  unscoped: {clean_text(reason)}")
    return lines


def scenario_batches(ids: Sequence[str]) -> list[list[str]]:
    size = SUBSET_MAX_SCENARIOS
    return [list(ids[start : start + size]) for start in range(0, len(ids), size)]


def run_body(config: AffectedConfig, scenario_ids: Sequence[str]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "target_id": config.target_id,
        "scenario_ids": list(scenario_ids),
        "base_url_override": config.preview_url,
        "commit_sha": config.commit,
    }
    if config.marker is not None:
        body["marker"] = {"path": config.marker.path, "expected_text": config.marker.expected_text}
    if config.overlay:
        body["environment_overlay"] = dict(config.overlay)
    return body


def idempotency_key_of(commit: str, scenario_ids: Sequence[str], position: int) -> str:
    digest = hashlib.sha256("\n".join(scenario_ids).encode("utf-8")).hexdigest()[:16]
    return f"affected-{commit[:SHORT_COMMIT_LENGTH]}-{position}-{digest}"[
        :IDEMPOTENCY_KEY_MAX_LENGTH
    ]


def int_of(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def describe_run(payload: Mapping[str, Any]) -> str:
    counters = payload.get("counters")
    counts = counters if isinstance(counters, dict) else {}
    parts = " ".join(
        f"{name} {int_of(counts.get(name))}"
        for name in ("pass", "fail", "flaky", "uncertain", "skipped")
    )
    return f"{clean_text(payload.get('status') or 'unknown')}: {parts}"


def counter_exit_code(payload: Mapping[str, Any]) -> int:
    counters = payload.get("counters")
    counts = counters if isinstance(counters, dict) else {}
    status = payload.get("status")
    if int_of(counts.get("fail")) > 0 or int_of(counts.get("flaky")) > 0 or status == "failed":
        return EXIT_FAIL
    if status == "canceled":
        return EXIT_ERROR
    if status == "budget_exceeded" or int_of(counts.get("uncertain")) > 0:
        return EXIT_UNCERTAIN
    return EXIT_PASS if int_of(counts.get("pass")) > 0 else EXIT_UNCERTAIN


def decision_exit_code(decision: Mapping[str, Any]) -> int:
    code = decision.get("exit_code")
    if isinstance(code, bool) or not isinstance(code, int) or code not in DECISION_EXIT_CODES:
        raise AffectedError("the gate answer has no valid exit code")
    return code


def decision_lines(decision: Mapping[str, Any]) -> list[str]:
    status = clean_text(decision.get("status") or "unknown")
    summary = clean_text(decision.get("summary") or "")
    lines = [f"gate: {status}" + (f": {summary}" if summary else "")]
    for key, title in DECISION_SECTIONS:
        raw = decision.get(key)
        items = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        if items:
            lines.append(f"{title} ({len(items)})")
            lines.extend(f"  - {clean_text(item.get('title') or 'untitled')}" for item in items)
    return lines


def combined_exit_code(codes: Sequence[int]) -> int:
    for code in (EXIT_FAIL, EXIT_ERROR, EXIT_UNCERTAIN):
        if code in codes:
            return code
    return EXIT_PASS


def report_link(config: AffectedConfig, run_id: str) -> str:
    base = config.report_base_url or config.api_url
    suffix = f"/runs/{run_id}" if config.report_base_url else RUN_PATH.format(run_id=run_id)
    return f"{base}{suffix}"


def wait_for_terminal(
    client: JsonClient, run_id: str, deadline: float, poll_seconds: float
) -> dict[str, Any]:
    path = RUN_PATH.format(run_id=run_id)
    failures = 0
    shown = ""
    while True:
        try:
            payload = client.send("GET", path, deadline)
            failures = 0
        except AffectedError as error:
            failures += 1
            if failures >= CONSECUTIVE_POLL_FAILURES_ALLOWED:
                raise AffectedError(f"polling the run failed {failures} times: {error}") from None
        else:
            description = describe_run(payload)
            if description != shown:
                log(f"run {run_id} {description}")
                shown = description
            if payload.get("status") in TERMINAL_STATUSES:
                return payload
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AffectedError(f"timed out before run {run_id} finished")
        time.sleep(min(poll_seconds, remaining))


def fetch_decision(client: JsonClient, run_id: str, deadline: float) -> dict[str, Any] | None:
    try:
        return client.send("GET", GATE_PATH.format(run_id=run_id), deadline)
    except AffectedHttpError as error:
        if error.status == HTTP_NOT_FOUND:
            return None
        raise


def run_batch(
    client: JsonClient,
    config: AffectedConfig,
    scenario_ids: Sequence[str],
    position: int,
    deadline: float,
) -> int:
    key = idempotency_key_of(config.commit, scenario_ids, position)
    started = client.send(
        "POST",
        RUNS_PATH,
        deadline,
        body=run_body(config, scenario_ids),
        extra_headers={IDEMPOTENCY_HEADER: key},
    )
    try:
        run_id = str(uuid.UUID(str(started["run_id"])))
    except (KeyError, ValueError):
        raise AffectedError("starting the run did not answer with a run id") from None
    log(f"run {run_id} started with {len(scenario_ids)} scenario(s)")
    log(f"report {report_link(config, run_id)}")
    payload = wait_for_terminal(client, run_id, deadline, config.poll_seconds)
    if payload.get("status") == "canceled":
        log("the run was canceled, so it has no verdict")
        return EXIT_ERROR
    decision = fetch_decision(client, run_id, deadline)
    if decision is None:
        code = counter_exit_code(payload)
        log(f"the API has no gate decision, using the counters: {describe_run(payload)}")
        return code
    for line in decision_lines(decision):
        log(line)
    return decision_exit_code(decision)


def run_affected(config: AffectedConfig) -> int:
    deadline = time.monotonic() + config.max_seconds
    secrets = [config.service_key]
    secrets.extend(
        value for value in config.overlay.values() if len(value) >= OVERLAY_REDACT_MIN_LENGTH
    )
    client = JsonClient(config.api_url, {SERVICE_KEY_HEADER: config.service_key}, secrets)
    paths, dropped = usable_paths(git_changed_paths(config.base_ref))
    if dropped:
        log(f"{dropped} changed path(s) were left out: empty, over {MAX_PATH_CHARS} characters")
    if not paths:
        log("the change touches no file, nothing to run")
        return EXIT_UNCERTAIN if config.fail_on_empty else EXIT_PASS
    if len(paths) > MAX_PATHS:
        raise AffectedError(
            f"the change touches {len(paths)} files, more than the {MAX_PATHS} Tessa maps; "
            "run the commit tier instead"
        )
    log(f"{len(paths)} changed path(s) for commit {config.commit[:SHORT_COMMIT_LENGTH]}")
    impact = client.send(
        "POST",
        IMPACT_PATH.format(target_id=config.target_id),
        deadline,
        body={"paths": paths, "limit": config.limit},
    )
    for line in impact_lines(impact):
        log(line)
    scenario_ids = [
        parse_uuid(item, "a scenario id of the mapping")
        for item in string_list(impact.get("scenario_ids"))
    ]
    if impact.get("fallback") == "smoke_tier":
        log("the bundle maps no code to features, so the smoke tier runs instead of a subset")
    if not scenario_ids:
        log("no accepted scenario belongs to the change")
        return EXIT_UNCERTAIN if config.fail_on_empty else EXIT_PASS
    if impact.get("truncated") is True:
        log(f"the limit of {config.limit} cut scenarios off; raise --limit to run more")
    codes = [
        run_batch(client, config, batch, position, deadline)
        for position, batch in enumerate(scenario_batches(scenario_ids), start=1)
    ]
    code = combined_exit_code(codes)
    log(f"result {code}")
    return code


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    try:
        config = parse_config(argv, os.environ if environ is None else environ)
        return run_affected(config)
    except AffectedError as error:
        message = clean_text(error, ERROR_TEXT_LIMIT * 2)
        print(f"affected run: {message}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("affected run: interrupted", file=sys.stderr, flush=True)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
