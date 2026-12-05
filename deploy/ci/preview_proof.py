#!/usr/bin/env python3
import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, NoReturn

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNCERTAIN = 2
EXIT_ERROR = 3

API_URL_ENV = "TESSA_API_URL"
SERVICE_KEY_ENV = "TESSA_SERVICE_KEY"
REPORT_BASE_URL_ENV = "TESSA_REPORT_BASE_URL"
COMMIT_ENVS = ("GITHUB_SHA", "CI_COMMIT_SHA")
GITHUB_TOKEN_ENV = "GITHUB_TOKEN"
GITHUB_REPOSITORY_ENV = "GITHUB_REPOSITORY"
GITHUB_REF_ENV = "GITHUB_REF"
GITHUB_API_URL_ENV = "GITHUB_API_URL"
DEFAULT_GITHUB_API_URL = "https://api.github.com"

SERVICE_KEY_HEADER = "X-Service-Key"
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_KEY_MAX_LENGTH = 128
RUNS_PATH = "/api/v1/runs"
RUN_PATH = "/api/v1/runs/{run_id}"
RUN_SCENARIOS_PATH = "/api/v1/runs/{run_id}/scenarios"
RUN_SCENARIO_PATH = "/api/v1/run-scenarios/{run_scenario_id}"
FINDING_PATH = "/api/v1/findings/{finding_id}"
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
MARKER_REJECTION_STATUSES = frozenset({400, 409, 422})

COMMENT_MARKER = "<!-- tessa-preview-proof -->"
COMMENT_MAX_CHARACTERS = 60000
COMMENT_PAGE_SIZE = 100
COMMENT_PAGES_LIMIT = 20
SHORT_COMMIT_LENGTH = 10
FINDING_ID_PREFIX_LENGTH = 8

CONTROL_CHARACTERS = re.compile(
    r"[\x00-\x1f\x7f-\x9f  ​-‏‪-‮⁦-⁩﻿]+"
)
MARKDOWN_ESCAPES = str.maketrans(
    {
        "\\": "\\\\",
        "|": "\\|",
        "`": "\\`",
        "[": "\\[",
        "]": "\\]",
        "<": "&lt;",
        ">": "&gt;",
        "@": "&#64;",
    }
)
CODE_SPAN_ESCAPES = str.maketrans({"`": "'", "|": "\\|", "<": "(", ">": ")"})
LOG_COMMAND_PREFIXES =("::", "##[")
ZERO_WIDTH_SPACE = "​"
ITEM_TEXT_LIMIT = 300
TITLE_TEXT_LIMIT = 200
ERROR_TEXT_LIMIT = 300

TERMINAL_STATUSES = frozenset({"completed", "failed", "canceled", "budget_exceeded"})
FAILING_VERDICTS = frozenset({"fail", "flaky"})
NOT_RUN = "not run"
NO_VERDICT = "no verdict"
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
FOLLOW_UP_SECONDS = 120.0
SCENARIO_PAGE_SIZE = 200
SCENARIO_PAGES_LIMIT = 10
SUBSET_MAX_SCENARIOS = 50

PREVIEW_URL_PATTERN = re.compile(r"^https?://[^/\s@?#]+$")
PREVIEW_URL_MAX_LENGTH = 500
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,64}$")
COMMIT_MIN_MATCH = 7
MARKER_PATH_PATTERN = re.compile(r"^/([^/\s\\][^\s\\]*)?$")
MARKER_PATH_MAX_LENGTH = 200
MARKER_TEXT_MAX_LENGTH = 200
OVERLAY_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
OVERLAY_MAX_ENTRIES = 50
OVERLAY_VALUE_MAX_LENGTH = 4000
OVERLAY_REDACT_MIN_LENGTH = 6
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PULL_REF_PATTERN = re.compile(r"^refs/pull/(\d+)/")
REPORT_URL_PATTERN = re.compile(r"^https?://[^/\s]+(/\S*)?$")


class ProofError(Exception):
    pass


class ProofHttpError(ProofError):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class ProofArgumentParser(argparse.ArgumentParser):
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
class GithubTarget:
    api_url: str
    token: str
    repository: str
    pull_number: int


@dataclass(frozen=True, slots=True)
class ProofConfig:
    api_url: str
    service_key: str
    target_id: str
    preview_url: str
    commit: str
    marker: Marker | None
    scenario_ids: tuple[str, ...]
    finding_ids: tuple[str, ...]
    overlay: Mapping[str, str]
    max_seconds: float
    poll_seconds: float
    report_base_url: str | None
    github: GithubTarget | None


@dataclass(frozen=True, slots=True)
class ProofData:
    commit: str
    preview_url: str
    scenario_ids: Sequence[str]
    before_status: str
    after_status: str | None
    before_scenarios: Sequence[Mapping[str, Any]]
    after_scenarios: Sequence[Mapping[str, Any]]
    before_details: Mapping[str, Mapping[str, Any]]
    after_details: Mapping[str, Mapping[str, Any]]
    marker: Marker | None
    marker_error: str | None
    overlay_names: Sequence[str]
    findings: Sequence[Mapping[str, Any]]
    before_link: str
    after_link: str | None


@dataclass(frozen=True, slots=True)
class FinishedRun:
    run_id: str
    status: str
    scenarios: list[dict[str, Any]]


def build_parser() -> argparse.ArgumentParser:
    parser = ProofArgumentParser(
        description=(
            "Run the same scenarios on the shared target and on a preview deployment, and "
            "report both verdicts in one comment"
        ),
        epilog=(
            f"Reads {API_URL_ENV}, {SERVICE_KEY_ENV} (environment only) and "
            f"{REPORT_BASE_URL_ENV}. With --post-github it also reads {GITHUB_TOKEN_ENV} and "
            f"{GITHUB_REPOSITORY_ENV}. The comment goes to stdout, progress to stderr. Exit "
            "codes: 0 every scenario passes on the preview, 1 one fails there, 2 uncertain, "
            "3 usage, timeout or transport error."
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
    parser.add_argument("--marker-path", help="path of the route that names the deployed build")
    parser.add_argument("--marker-text", help="text that the marker route must contain")
    parser.add_argument(
        "--scenario-id", action="append", default=[], help="scenario to run, repeatable"
    )
    parser.add_argument(
        "--finding-id",
        action="append",
        default=[],
        help="run the scenario of this finding, repeatable",
    )
    parser.add_argument(
        "--overlay",
        action="append",
        default=[],
        help="NAME=VALUE for the preview only; NAME=@ENVVAR reads the value from the environment",
    )
    parser.add_argument(
        "--post-github",
        action="store_true",
        help="post or update one comment on the pull request",
    )
    parser.add_argument("--pr", help="pull request number (or taken from GITHUB_REF)")
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=DEFAULT_MAX_MINUTES,
        help="hard limit for both runs together, in minutes",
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
        raise ProofError(f"the API address is missing: pass --api-url or set {API_URL_ENV}")
    cleaned = raw.rstrip("/")
    if not REPORT_URL_PATTERN.match(cleaned):
        raise ProofError("the API address must be an http or https URL")
    return cleaned


def parse_service_key(raw: str | None) -> str:
    key = first_present(raw)
    if key is None:
        raise ProofError(f"the service key is missing: set {SERVICE_KEY_ENV}")
    if not (key.isascii() and key.isprintable()):
        raise ProofError(f"{SERVICE_KEY_ENV} holds characters that cannot be sent in a header")
    return key


def parse_uuid(raw: str, what: str) -> str:
    try:
        return str(uuid.UUID(raw.strip()))
    except ValueError:
        raise ProofError(f"{what} is not a UUID") from None


def parse_bounded(value: float, name: str, low: float, high: float) -> float:
    if not low <= value <= high:
        raise ProofError(f"{name} must be between {low:g} and {high:g}")
    return value


def parse_preview_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    if len(cleaned) > PREVIEW_URL_MAX_LENGTH or not PREVIEW_URL_PATTERN.match(cleaned):
        raise ProofError(
            "--preview-url must be an http or https origin without a path, such as "
            "https://pr-7.preview.example.test"
        )
    return cleaned


def parse_commit(raw: str | None) -> str:
    if raw is None:
        raise ProofError("the commit is missing: pass --commit")
    commit = raw.strip().lower()
    if not COMMIT_PATTERN.match(commit):
        raise ProofError("--commit must be a hexadecimal commit id of 7 to 64 characters")
    return commit


def parse_marker(path: str | None, text: str | None) -> Marker | None:
    if path is None and text is None:
        return None
    if path is None or text is None:
        raise ProofError("--marker-path and --marker-text go together")
    if len(path) > MARKER_PATH_MAX_LENGTH or not MARKER_PATH_PATTERN.match(path):
        raise ProofError("--marker-path must start with a single slash and hold no spaces")
    if not 1 <= len(text) <= MARKER_TEXT_MAX_LENGTH:
        raise ProofError(f"--marker-text must have 1 to {MARKER_TEXT_MAX_LENGTH} characters")
    return Marker(path=path, expected_text=text)


def parse_overlay(items: Sequence[str], environ: Mapping[str, str]) -> dict[str, str]:
    if len(items) > OVERLAY_MAX_ENTRIES:
        raise ProofError(f"--overlay can be given at most {OVERLAY_MAX_ENTRIES} times")
    overlay: dict[str, str] = {}
    for item in items:
        name, separator, raw_value = item.partition("=")
        if not separator or not OVERLAY_NAME_PATTERN.match(name):
            raise ProofError(f"--overlay needs NAME=VALUE or NAME=@ENVVAR: {clean_text(name)}")
        if name in overlay:
            raise ProofError(f"--overlay names {name} twice")
        value = raw_value
        if raw_value.startswith("@"):
            source = raw_value[1:]
            if not OVERLAY_NAME_PATTERN.match(source):
                raise ProofError(f"--overlay {name} names an invalid environment variable")
            value = environ.get(source, "")
            if not value:
                raise ProofError(f"--overlay {name} reads {source}, which is not set or is empty")
        if len(value) > OVERLAY_VALUE_MAX_LENGTH:
            raise ProofError(f"--overlay {name} is longer than {OVERLAY_VALUE_MAX_LENGTH}")
        overlay[name] = value
    return overlay


def parse_pull_number(explicit: str | None, ref: str | None) -> int:
    if explicit is not None:
        if not explicit.strip().isdecimal() or int(explicit) < 1:
            raise ProofError("--pr must be a pull request number")
        return int(explicit)
    match = PULL_REF_PATTERN.match(ref or "")
    if match is None:
        raise ProofError(f"the pull request is unknown: pass --pr or run on {GITHUB_REF_ENV}")
    return int(match.group(1))


def parse_github(
    arguments: argparse.Namespace, environ: Mapping[str, str]
) -> GithubTarget | None:
    if not arguments.post_github:
        return None
    token = first_present(environ.get(GITHUB_TOKEN_ENV))
    if token is None:
        raise ProofError(f"--post-github needs {GITHUB_TOKEN_ENV} in the environment")
    if not (token.isascii() and token.isprintable()):
        raise ProofError(f"{GITHUB_TOKEN_ENV} holds characters that cannot be sent in a header")
    repository = first_present(environ.get(GITHUB_REPOSITORY_ENV))
    if repository is None or not REPOSITORY_PATTERN.match(repository):
        raise ProofError(f"--post-github needs {GITHUB_REPOSITORY_ENV} as owner/name")
    configured = first_present(environ.get(GITHUB_API_URL_ENV)) or DEFAULT_GITHUB_API_URL
    api_url = configured.rstrip("/")
    if not api_url.startswith("https://") or not REPORT_URL_PATTERN.match(api_url):
        raise ProofError(f"{GITHUB_API_URL_ENV} must be an https URL")
    return GithubTarget(
        api_url=api_url,
        token=token,
        repository=repository,
        pull_number=parse_pull_number(arguments.pr, environ.get(GITHUB_REF_ENV)),
    )


def parse_config(argv: Sequence[str] | None, environ: Mapping[str, str]) -> ProofConfig:
    arguments = build_parser().parse_args(argv)
    scenario_ids = tuple(
        dict.fromkeys(parse_uuid(raw, "a --scenario-id") for raw in arguments.scenario_id)
    )
    finding_ids = tuple(
        dict.fromkeys(parse_uuid(raw, "a --finding-id") for raw in arguments.finding_id)
    )
    if not scenario_ids and not finding_ids:
        raise ProofError("name at least one --scenario-id or --finding-id")
    if len(scenario_ids) > SUBSET_MAX_SCENARIOS:
        raise ProofError(f"a subset run holds at most {SUBSET_MAX_SCENARIOS} scenarios")
    report_base_url = first_present(arguments.report_base_url, environ.get(REPORT_BASE_URL_ENV))
    if report_base_url is not None and not REPORT_URL_PATTERN.match(report_base_url.rstrip("/")):
        raise ProofError("the report base URL must be an http or https URL")
    return ProofConfig(
        api_url=parse_api_url(first_present(arguments.api_url, environ.get(API_URL_ENV))),
        service_key=parse_service_key(environ.get(SERVICE_KEY_ENV)),
        target_id=parse_uuid(arguments.target_id, "--target-id"),
        preview_url=parse_preview_url(arguments.preview_url),
        commit=parse_commit(
            first_present(arguments.commit, *(environ.get(name) for name in COMMIT_ENVS))
        ),
        marker=parse_marker(arguments.marker_path, arguments.marker_text),
        scenario_ids=scenario_ids,
        finding_ids=finding_ids,
        overlay=parse_overlay(arguments.overlay, environ),
        max_seconds=parse_bounded(
            arguments.max_minutes, "--max-minutes", 0.5, MAX_MINUTES_CEILING
        )
        * 60,
        poll_seconds=parse_bounded(
            arguments.poll_seconds, "--poll-seconds", POLL_SECONDS_FLOOR, POLL_SECONDS_CEILING
        ),
        report_base_url=None if report_base_url is None else report_base_url.rstrip("/"),
        github=parse_github(arguments, environ),
    )


def clean_text(value: object, limit: int = ITEM_TEXT_LIMIT) -> str:
    text = " ".join(CONTROL_CHARACTERS.sub(" ", str(value)).split())
    if len(text) > limit:
        return f"{text[: limit - 3]}..."
    return text


def md_text(value: object, limit: int = ITEM_TEXT_LIMIT) -> str:
    return clean_text(value, limit).translate(MARKDOWN_ESCAPES) or "-"


def code_span(value: object, limit: int = ITEM_TEXT_LIMIT) -> str:
    text = clean_text(value, limit).translate(CODE_SPAN_ESCAPES)
    return f"`{text or '-'}`"


def markdown_url(url: str) -> str:
    replacements = {" ": "%20", "(": "%28", ")": "%29", "<": "%3C", ">": "%3E"}
    return "".join(replacements.get(character, character) for character in url)


def log_safe(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        for prefix in LOG_COMMAND_PREFIXES:
            if stripped.startswith(prefix):
                line = line.replace(prefix, f"{prefix[0]}{ZERO_WIDTH_SPACE}{prefix[1:]}", 1)
                break
        lines.append(line)
    return "\n".join(lines)


def log(message: str) -> None:
    print(log_safe(f"preview proof: {message}"), file=sys.stderr, flush=True)


def int_of(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def as_object(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProofError(f"{what} did not answer with a JSON object")
    return value


def as_items(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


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
        detail = ""
        try:
            error = json.loads(body).get("error", {})
            detail = f"{error.get('code', '')}: {error.get('message', '')}".strip(": ")
        except (ValueError, AttributeError):
            detail = body[:ERROR_TEXT_LIMIT].decode("utf-8", errors="replace").strip()
        detail = clean_text(self.redact(detail), ERROR_TEXT_LIMIT)
        text = f"{method} {path.partition('?')[0]} answered HTTP {status}"
        return f"{text} ({detail})" if detail else text

    def once(
        self, method: str, path: str, extra_headers: Mapping[str, str], body: object | None
    ) -> Any:
        headers = {"Accept": "application/json", **self.headers, **extra_headers}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=data, method=method, headers=headers
        )
        with self.opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read())

    def send(
        self,
        method: str,
        path: str,
        deadline: float,
        body: object | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Any:
        last_problem = "no answer"
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                return self.once(method, path, extra_headers or {}, body)
            except urllib.error.HTTPError as error:
                if error.code not in RETRYABLE_HTTP_STATUSES:
                    raise ProofHttpError(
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
        raise ProofError(f"{method} {path.partition('?')[0]} failed: {last_problem}")


def run_body(config: ProofConfig, scenario_ids: Sequence[str], preview: bool) -> dict[str, Any]:
    body: dict[str, Any] = {"target_id": config.target_id, "scenario_ids": list(scenario_ids)}
    if preview:
        body["base_url_override"] = config.preview_url
        body["commit_sha"] = config.commit
        if config.marker is not None:
            body["marker"] = {
                "path": config.marker.path,
                "expected_text": config.marker.expected_text,
            }
        if config.overlay:
            body["environment_overlay"] = dict(config.overlay)
    return body


def idempotency_key_of(phase: str, commit: str) -> str:
    key = f"preview-proof-{phase}-{commit[:SHORT_COMMIT_LENGTH]}-{uuid.uuid4().hex}"
    return key[:IDEMPOTENCY_KEY_MAX_LENGTH]


def start_run(
    client: JsonClient, body: Mapping[str, Any], phase: str, commit: str, deadline: float
) -> str:
    payload = as_object(
        client.send(
            "POST",
            RUNS_PATH,
            deadline,
            body=body,
            extra_headers={IDEMPOTENCY_HEADER: idempotency_key_of(phase, commit)},
        ),
        f"POST {RUNS_PATH}",
    )
    try:
        return str(uuid.UUID(str(payload["run_id"])))
    except (KeyError, ValueError):
        raise ProofError("starting the run did not answer with a run id") from None


def describe_run(payload: Mapping[str, Any]) -> str:
    counters = payload.get("counters")
    counts = counters if isinstance(counters, dict) else {}
    parts = " ".join(
        f"{name} {int_of(counts.get(name))}"
        for name in ("pass", "fail", "flaky", "uncertain", "skipped")
    )
    return f"{clean_text(payload.get('status') or 'unknown')}: {parts}"


def wait_for_terminal(
    client: JsonClient, run_id: str, phase: str, deadline: float, poll_seconds: float
) -> dict[str, Any]:
    path = RUN_PATH.format(run_id=run_id)
    failures = 0
    shown = ""
    while True:
        try:
            payload = as_object(client.send("GET", path, deadline), f"GET {path}")
            failures = 0
        except ProofError as error:
            failures += 1
            if failures >= CONSECUTIVE_POLL_FAILURES_ALLOWED:
                raise ProofError(
                    f"polling the {phase} run failed {failures} times: {error}"
                ) from None
        else:
            description = describe_run(payload)
            if description != shown:
                log(f"{phase} run {description}")
                shown = description
            if payload.get("status") in TERMINAL_STATUSES:
                return payload
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProofError(f"timed out before the {phase} run {run_id} finished")
        time.sleep(min(poll_seconds, remaining))


def list_run_scenarios(client: JsonClient, run_id: str, deadline: float) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(SCENARIO_PAGES_LIMIT):
        query = {"limit": str(SCENARIO_PAGE_SIZE)}
        if cursor:
            query["cursor"] = cursor
        path = f"{RUN_SCENARIOS_PATH.format(run_id=run_id)}?{urllib.parse.urlencode(query)}"
        page = as_object(client.send("GET", path, deadline), "the scenario list")
        items.extend(as_items(page.get("items")))
        next_cursor = page.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            return items
        cursor = next_cursor
    raise ProofError("the run has more scenario pages than this script reads")


def finish_run(
    client: JsonClient,
    config: ProofConfig,
    preview: bool,
    scenario_ids: Sequence[str],
    deadline: float,
) -> FinishedRun:
    phase = "after" if preview else "before"
    run_id = start_run(
        client, run_body(config, scenario_ids, preview), phase, config.commit, deadline
    )
    log(f"{phase} run {run_id} started")
    payload = wait_for_terminal(client, run_id, phase, deadline, config.poll_seconds)
    status = str(payload.get("status"))
    if status == "canceled":
        raise ProofError(f"the {phase} run {run_id} was canceled")
    return FinishedRun(run_id, status, list_run_scenarios(client, run_id, deadline))


def fetch_finding(client: JsonClient, finding_id: str, deadline: float) -> dict[str, Any]:
    path = FINDING_PATH.format(finding_id=finding_id)
    return as_object(client.send("GET", path, deadline), f"GET {path}")


def resolve_scenarios(
    client: JsonClient, config: ProofConfig, deadline: float
) -> tuple[list[str], list[dict[str, Any]]]:
    scenario_ids = list(config.scenario_ids)
    findings: list[dict[str, Any]] = []
    for finding_id in config.finding_ids:
        finding = fetch_finding(client, finding_id, deadline)
        if str(finding.get("target_id", "")).lower() != config.target_id:
            raise ProofError(f"finding {finding_id} belongs to another target")
        scenario_id = finding.get("scenario_id")
        if not isinstance(scenario_id, str):
            raise ProofError(f"finding {finding_id} has no scenario to run")
        scenario_ids.append(parse_uuid(scenario_id, f"the scenario of finding {finding_id}"))
        findings.append(finding)
    unique = list(dict.fromkeys(scenario_ids))
    if len(unique) > SUBSET_MAX_SCENARIOS:
        raise ProofError(f"a subset run holds at most {SUBSET_MAX_SCENARIOS} scenarios")
    return unique, findings


def refresh_findings(
    client: JsonClient, finding_ids: Sequence[str], previous: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + FOLLOW_UP_SECONDS
    refreshed: list[dict[str, Any]] = []
    for finding_id, old in zip(finding_ids, previous, strict=True):
        try:
            refreshed.append(fetch_finding(client, finding_id, deadline))
        except ProofError as error:
            log(f"could not reload finding {finding_id}: {error}")
            refreshed.append(old)
    return refreshed


def scenario_index(items: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(item.get("scenario_id")): item for item in items}


def verdict_status(item: Mapping[str, Any] | None) -> str:
    if item is None:
        return NOT_RUN
    verdict = item.get("verdict")
    if isinstance(verdict, Mapping):
        status = verdict.get("status")
        if isinstance(status, str) and status:
            return status
    return NO_VERDICT


def verdict_reason(source: Mapping[str, Any] | None) -> str:
    verdict = None if source is None else source.get("verdict")
    if isinstance(verdict, Mapping):
        for key in ("reason", "reason_code"):
            value = verdict.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def steps_of(detail: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    steps = as_items(None if detail is None else detail.get("steps"))
    return sorted(steps, key=lambda step: (int_of(step.get("attempt")), int_of(step.get("index"))))


def failing_step(steps: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    return next((step for step in steps if verdict_status(step) in FAILING_VERDICTS), None)


def passing_counterpart(
    failing: Mapping[str, Any] | None, steps: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    if failing is None:
        return None
    passing = [step for step in steps if verdict_status(step) == "pass"]
    same_index = [step for step in passing if step.get("index") == failing.get("index")]
    for step in same_index:
        if step.get("label") == failing.get("label"):
            return step
    if same_index:
        return same_index[0]
    return next((step for step in passing if step.get("label") == failing.get("label")), None)


def step_number(step: Mapping[str, Any]) -> int:
    return int_of(step.get("index")) + 1


def after_verdicts(data: ProofData) -> list[str]:
    index = scenario_index(data.after_scenarios)
    return [verdict_status(index.get(scenario_id)) for scenario_id in data.scenario_ids]


def exit_code_of(data: ProofData) -> int:
    verdicts = after_verdicts(data)
    if any(verdict in FAILING_VERDICTS for verdict in verdicts):
        return EXIT_FAIL
    if data.after_status == "canceled":
        return EXIT_ERROR
    everything_passes = bool(verdicts) and all(verdict == "pass" for verdict in verdicts)
    if everything_passes and data.after_status == "completed" and data.marker_error is None:
        return EXIT_PASS
    return EXIT_UNCERTAIN


def outcome_name(code: int) -> str:
    return {
        EXIT_PASS: "pass",
        EXIT_FAIL: "fail",
        EXIT_UNCERTAIN: "uncertain",
        EXIT_ERROR: "error",
    }[code]


def fixed_scenario_ids(data: ProofData) -> list[str]:
    before = scenario_index(data.before_scenarios)
    after = scenario_index(data.after_scenarios)
    return [
        scenario_id
        for scenario_id in data.scenario_ids
        if verdict_status(before.get(scenario_id)) in FAILING_VERDICTS
        and verdict_status(after.get(scenario_id)) == "pass"
    ]


def scenario_title(data: ProofData, scenario_id: str) -> str:
    for items in (data.after_scenarios, data.before_scenarios):
        title = scenario_index(items).get(scenario_id, {}).get("title")
        if isinstance(title, str) and title.strip():
            return title
    return scenario_id


def table_lines(data: ProofData) -> list[str]:
    before = scenario_index(data.before_scenarios)
    after = scenario_index(data.after_scenarios)
    lines = [
        "| Scenario | Before (shared target) | After (preview) |",
        "|---|---|---|",
    ]
    for scenario_id in data.scenario_ids:
        title = md_text(scenario_title(data, scenario_id), TITLE_TEXT_LIMIT)
        lines.append(
            f"| {title} | {md_text(verdict_status(before.get(scenario_id)))} "
            f"| {md_text(verdict_status(after.get(scenario_id)))} |"
        )
    return lines


def fixed_lines(data: ProofData, scenario_id: str) -> list[str]:
    lines = [f"**{md_text(scenario_title(data, scenario_id), TITLE_TEXT_LIMIT)}**"]
    before_detail = data.before_details.get(scenario_id)
    after_detail = data.after_details.get(scenario_id)
    failing = failing_step(steps_of(before_detail))
    if failing is None:
        lines.append("- Before: no failing step was recorded.")
    else:
        reason = (
            verdict_reason(failing) or verdict_reason(before_detail) or "no reason recorded"
        )
        lines.append(
            f"- Before, step {step_number(failing)} {code_span(failing.get('label'))} "
            f"{md_text(verdict_status(failing))}: {md_text(reason)}"
        )
    passing = passing_counterpart(failing, steps_of(after_detail))
    if passing is None:
        lines.append("- After: the scenario passes.")
    else:
        lines.append(
            f"- After, step {step_number(passing)} {code_span(passing.get('label'))} passed."
        )
    return lines


def commit_matches(recorded: str, commit: str) -> bool:
    left, right = recorded.strip().lower(), commit.strip().lower()
    if min(len(left), len(right)) < COMMIT_MIN_MATCH:
        return False
    return left.startswith(right) or right.startswith(left)


def finding_line(finding: Mapping[str, Any], commit: str) -> str:
    title = md_text(finding.get("title") or "untitled", TITLE_TEXT_LIMIT)
    short_id = clean_text(finding.get("id"))[:FINDING_ID_PREFIX_LENGTH]
    status = clean_text(finding.get("status") or "unknown")
    recorded = finding.get("verified_commit")
    if status == "resolved":
        outcome = "already resolved"
    elif isinstance(recorded, str) and commit_matches(recorded, commit):
        outcome = f"verified on {code_span(commit[:SHORT_COMMIT_LENGTH])}"
        url = finding.get("verified_url")
        if isinstance(url, str) and url.strip():
            outcome = f"{outcome} at {code_span(url)}"
        outcome = f"{outcome}, not resolved until the shared target passes"
    else:
        outcome = "not verified on this commit"
    return f"- {title} ({code_span(short_id)}): status {code_span(status)}, {outcome}"


def marker_line(data: ProofData) -> str:
    if data.marker is None:
        return "Marker: not checked, no marker was given."
    if data.marker_error is not None:
        return f"Marker: not confirmed. {md_text(data.marker_error)}"
    return (
        f"Marker: confirmed. {code_span(data.marker.path)} contained "
        f"{code_span(data.marker.expected_text)} before the preview run started."
    )


def run_links_line(data: ProofData) -> str:
    before = f"[before, shared target]({markdown_url(data.before_link)}) "
    before += f"({md_text(data.before_status)})"
    if data.after_link is None:
        return f"Runs: {before}, after: not started."
    after = f"[after, preview]({markdown_url(data.after_link)}) ({md_text(data.after_status)})"
    return f"Runs: {before}, {after}."


def build_comment(data: ProofData) -> str:
    code = exit_code_of(data)
    short = data.commit[:SHORT_COMMIT_LENGTH]
    lines = [
        COMMENT_MARKER,
        f"## Tessa preview proof for {code_span(short)}",
        "",
        f"Result: **{outcome_name(code)}**. Preview: {code_span(data.preview_url)}",
        "",
        *table_lines(data),
    ]
    fixed = fixed_scenario_ids(data)
    if fixed:
        lines.extend(["", "### Failing before, passing after"])
        for scenario_id in fixed:
            lines.extend(["", *fixed_lines(data, scenario_id)])
    lines.extend(["", "### Marker", "", marker_line(data)])
    if data.overlay_names:
        names = ", ".join(code_span(name) for name in data.overlay_names)
        lines.extend(["", f"Environment overlay: {names}. The values are not shown."])
    lines.extend(["", "### Findings", ""])
    if code == EXIT_PASS:
        lines.append(
            f"Verified on {code_span(short)}, not resolved until the shared target passes."
        )
    else:
        lines.append(
            f"Not verified on {code_span(short)}: the preview did not pass every scenario."
        )
    if data.findings:
        lines.extend(["", *(finding_line(finding, data.commit) for finding in data.findings)])
    lines.extend(["", run_links_line(data), ""])
    return "\n".join(lines)


def report_link(config: ProofConfig, run_id: str) -> str:
    base = config.report_base_url or config.api_url
    suffix = f"/runs/{run_id}" if config.report_base_url else RUN_PATH.format(run_id=run_id)
    return f"{base}{suffix}"


def fit_comment(body: str) -> str:
    if len(body) <= COMMENT_MAX_CHARACTERS:
        return body
    notice = "The comment was cut: it is longer than GitHub allows."
    return f"{body[:COMMENT_MAX_CHARACTERS]}\n\n{notice}\n"


def find_comment_id(client: JsonClient, github: GithubTarget, deadline: float) -> int | None:
    base = f"/repos/{github.repository}/issues/{github.pull_number}/comments"
    for page in range(1, COMMENT_PAGES_LIMIT + 1):
        path = f"{base}?per_page={COMMENT_PAGE_SIZE}&page={page}"
        comments = as_items(client.send("GET", path, deadline))
        for comment in comments:
            body = comment.get("body")
            identifier = comment.get("id")
            if (
                isinstance(body, str)
                and body.lstrip().startswith(COMMENT_MARKER)
                and isinstance(identifier, int)
            ):
                return identifier
        if len(comments) < COMMENT_PAGE_SIZE:
            return None
    return None


def post_github_comment(
    client: JsonClient, github: GithubTarget, body: str, deadline: float
) -> str:
    payload = {"body": fit_comment(body)}
    existing = find_comment_id(client, github, deadline)
    if existing is not None:
        path = f"/repos/{github.repository}/issues/comments/{existing}"
        try:
            client.send("PATCH", path, deadline, body=payload)
        except ProofHttpError as error:
            if error.status not in (HTTP_FORBIDDEN, HTTP_NOT_FOUND):
                raise
        else:
            return "updated"
    path = f"/repos/{github.repository}/issues/{github.pull_number}/comments"
    client.send("POST", path, deadline, body=payload)
    return "created"


def fetch_details(
    client: JsonClient,
    scenario_ids: Sequence[str],
    items: Sequence[Mapping[str, Any]],
    deadline: float,
) -> dict[str, Mapping[str, Any]]:
    index = scenario_index(items)
    details: dict[str, Mapping[str, Any]] = {}
    for scenario_id in scenario_ids:
        run_scenario_id = index.get(scenario_id, {}).get("id")
        if not isinstance(run_scenario_id, str):
            continue
        path = RUN_SCENARIO_PATH.format(run_scenario_id=run_scenario_id)
        try:
            details[scenario_id] = as_object(client.send("GET", path, deadline), f"GET {path}")
        except ProofError as error:
            log(f"no step details for scenario {scenario_id}: {error}")
    return details


def is_marker_rejection(error: ProofHttpError, config: ProofConfig) -> bool:
    return (
        config.marker is not None
        and error.status in MARKER_REJECTION_STATUSES
        and "marker" in str(error).lower()
    )


def secrets_of(config: ProofConfig) -> list[str]:
    values = (value for value in config.overlay.values() if len(value) >= OVERLAY_REDACT_MIN_LENGTH)
    return [config.service_key, *values]


def run_proof(config: ProofConfig) -> int:
    deadline = time.monotonic() + config.max_seconds
    client = JsonClient(
        config.api_url, {SERVICE_KEY_HEADER: config.service_key}, secrets_of(config)
    )
    scenario_ids, findings = resolve_scenarios(client, config, deadline)
    before = finish_run(client, config, False, scenario_ids, deadline)
    after: FinishedRun | None = None
    marker_error: str | None = None
    try:
        after = finish_run(client, config, True, scenario_ids, deadline)
    except ProofHttpError as error:
        if not is_marker_rejection(error, config):
            raise
        marker_error = str(error)
        log(f"the preview run was refused: {marker_error}")
    follow_up = time.monotonic() + FOLLOW_UP_SECONDS
    after_scenarios = [] if after is None else after.scenarios
    data = ProofData(
        commit=config.commit,
        preview_url=config.preview_url,
        scenario_ids=scenario_ids,
        before_status=before.status,
        after_status=None if after is None else after.status,
        before_scenarios=before.scenarios,
        after_scenarios=after_scenarios,
        before_details={},
        after_details={},
        marker=config.marker,
        marker_error=marker_error,
        overlay_names=list(config.overlay),
        findings=findings
        if after is None
        else refresh_findings(client, config.finding_ids, findings),
        before_link=report_link(config, before.run_id),
        after_link=None if after is None else report_link(config, after.run_id),
    )
    fixed = fixed_scenario_ids(data)
    data = replace(
        data,
        before_details=fetch_details(client, fixed, before.scenarios, follow_up),
        after_details=fetch_details(client, fixed, after_scenarios, follow_up),
    )
    comment = build_comment(data)
    print(log_safe(comment), flush=True)
    if config.github is not None:
        github_client = JsonClient(
            config.github.api_url,
            {
                "Authorization": f"Bearer {config.github.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "tessa-preview-proof",
            },
            [config.github.token],
        )
        action = post_github_comment(github_client, config.github, comment, follow_up)
        log(f"the pull request comment was {action}")
    return exit_code_of(data)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    try:
        config = parse_config(argv, os.environ if environ is None else environ)
        return run_proof(config)
    except ProofError as error:
        log(clean_text(error, ERROR_TEXT_LIMIT * 2))
    except KeyboardInterrupt:
        log("interrupted")
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
