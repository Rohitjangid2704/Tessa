"""Walk the repair loop of Tessa from a script, with the standard library only.

Prepare: a stack that runs, the demo started with TESSA_DEMO_RENAME_BUTTON=1, a target whose bundle is
the demo bundle and whose scenario `demo-browser-send` was accepted. The script starts a run of that
scenario, checks that it failed on a missing element and that `repair-candidates` lists it with the
old selector. It does not repair anything: that is the work of `/tessa:repair`.

With TESSA_SMOKE_REPAIRED_BUNDLE set to a `tessa/` folder in which the scenario was repaired (its
manifest carries the token of the target), the script also uploads that folder, links it to the failure
and checks that the new version waits for review, marked as a repair, and that the scenario is no longer
a candidate.

Environment: TESSA_SMOKE_TOKEN (an API token of a member), TESSA_SMOKE_TARGET_ID, TESSA_SMOKE_API_URL
(default http://127.0.0.1:8000), TESSA_SMOKE_RUN_TIMEOUT (seconds, default 900).
"""

import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any

API_URL = os.environ.get("TESSA_SMOKE_API_URL", "http://127.0.0.1:8000").rstrip("/")
API_PREFIX = "/api/v1"
RUN_TIMEOUT_SECONDS = float(os.environ.get("TESSA_SMOKE_RUN_TIMEOUT", "900"))
POLL_SECONDS = 3.0
REQUEST_TIMEOUT_SECONDS = 60.0
SCENARIO_KEY = "demo-browser-send"
OLD_SELECTOR = "#send-message"
TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "canceled", "budget_exceeded"})
PENDING_STATUSES = frozenset({"validating", "in_review"})
ARCHIVE_PREFIX = "tessa/"


class SmokeFailure(Exception):
    pass


class Api:
    def __init__(self, token: str) -> None:
        self.token = token

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        raw: bytes | None = None,
    ) -> tuple[int, Any]:
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        request = urllib.request.Request(
            f"{API_URL}{API_PREFIX}{path}", data=data, method=method
        )
        request.add_header("Authorization", f"Bearer {self.token}")
        if raw is None and body is not None:
            request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                text = response.read().decode("utf-8")
                return response.status, json.loads(text) if text else None
        except urllib.error.HTTPError as error:
            text = error.read().decode("utf-8", errors="replace")
            try:
                return error.code, json.loads(text)
            except ValueError:
                return error.code, text

    def expect(self, wanted: int | tuple[int, ...], result: tuple[int, Any], what: str) -> Any:
        status, body = result
        accepted = (wanted,) if isinstance(wanted, int) else wanted
        if status not in accepted:
            raise SmokeFailure(f"{what}: HTTP {status} {str(body)[:300]}")
        return body


def find_scenario(api: Api, target_id: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"target_id": target_id, "limit": 200})
    page = api.expect(200, api.call("GET", f"/scenarios?{query}"), "list scenarios")
    for item in page["items"]:
        if (item.get("provenance") or {}).get("authored_key") == SCENARIO_KEY:
            return dict(item)
    raise SmokeFailure(f"the target has no scenario {SCENARIO_KEY}; upload the demo bundle first")


def run_scenario(api: Api, target_id: str, scenario_id: str) -> str:
    handle = api.expect(
        202,
        api.call(
            "POST",
            "/runs",
            {"target_id": target_id, "scenario_ids": [scenario_id], "reset_seed": False},
            {"Idempotency-Key": f"repair-walk-{uuid.uuid4()}"},
        ),
        "start the run",
    )
    run_id = str(handle["run_id"])
    deadline = time.monotonic() + RUN_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        run = api.expect(200, api.call("GET", f"/runs/{run_id}"), "read the run")
        if run["status"] in TERMINAL_RUN_STATUSES:
            if run["status"] != "completed":
                raise SmokeFailure(f"the run ended {run['status']}")
            return run_id
        time.sleep(POLL_SECONDS)
    raise SmokeFailure(f"the run did not finish in {RUN_TIMEOUT_SECONDS:.0f} seconds")


def candidates(api: Api, target_id: str) -> list[dict[str, Any]]:
    found = api.expect(
        200, api.call("GET", f"/targets/{target_id}/repair-candidates"), "list repair candidates"
    )
    return [dict(item) for item in found["items"]]


def candidate_of(items: list[dict[str, Any]], scenario_id: str, run_id: str) -> dict[str, Any]:
    for item in items:
        if item["scenario_id"] == scenario_id and item["run_id"] == run_id:
            return item
    raise SmokeFailure(
        "the failed scenario is not a repair candidate; is the demo running with "
        "TESSA_DEMO_RENAME_BUTTON=1 and was the scenario accepted?"
    )


def check_candidate(item: dict[str, Any]) -> None:
    if item["failure_code"] != "element_missing":
        raise SmokeFailure(f"failure code {item['failure_code']}")
    if OLD_SELECTOR not in item["selector"]:
        raise SmokeFailure(f"selector {item['selector']!r} does not name {OLD_SELECTOR}")
    if not isinstance(item["step_index"], int) or item["step_index"] < 0:
        raise SmokeFailure(f"step index {item['step_index']!r}")


def zip_folder(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                archive.write(path, ARCHIVE_PREFIX + path.relative_to(folder).as_posix())
    return buffer.getvalue()


def multipart(fields: dict[str, str], file_bytes: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = b""
    for name, value in fields.items():
        body += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        ).encode()
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="tessa.zip"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode()
    body += file_bytes + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def upload_repaired(api: Api, target_id: str, folder: Path) -> None:
    body, content_type = multipart(
        {"target_id": target_id, "note": "repair walk"}, zip_folder(folder)
    )
    uploaded = api.expect(
        (200, 201),
        api.call(
            "POST",
            "/bundles",
            raw=body,
            headers={"Content-Type": content_type, "Idempotency-Key": f"repair-bundle-{uuid.uuid4()}"},
        ),
        "upload the repaired bundle",
    )
    if not uploaded["created"]:
        raise SmokeFailure("the bundle is identical to a stored version; the scenario was not edited")


def link_and_check(api: Api, target_id: str, item: dict[str, Any]) -> None:
    scenario_id = item["scenario_id"]
    linked = api.expect(
        200,
        api.call(
            "POST",
            f"/scenarios/{scenario_id}/repair",
            {"run_id": item["run_id"], "step_index": item["step_index"]},
        ),
        "link the repair",
    )
    if linked["status"] not in PENDING_STATUSES:
        raise SmokeFailure(f"the new version is {linked['status']}, not waiting for review")
    scenario = api.expect(200, api.call("GET", f"/scenarios/{scenario_id}"), "read the scenario")
    mark = (scenario.get("provenance") or {}).get("repaired_from") or {}
    if scenario["status"] not in PENDING_STATUSES:
        raise SmokeFailure(f"the scenario is {scenario['status']}")
    if mark.get("run_id") != item["run_id"] or OLD_SELECTOR not in str(mark.get("selector")):
        raise SmokeFailure(f"the repair mark is {mark}")
    if any(entry["scenario_id"] == scenario_id for entry in candidates(api, target_id)):
        raise SmokeFailure("the repaired scenario is still a candidate")


def walk(api: Api, target_id: str, repaired: Path | None) -> str:
    scenario = find_scenario(api, target_id)
    if scenario["status"] != "accepted":
        raise SmokeFailure(f"the scenario is {scenario['status']}; accept it first")
    run_id = run_scenario(api, target_id, scenario["id"])
    item = candidate_of(candidates(api, target_id), scenario["id"], run_id)
    check_candidate(item)
    summary = f"{item['selector']} missing at step {item['step_index'] + 1} of run {run_id[:8]}"
    if repaired is None:
        return f"{summary}; upload skipped, set TESSA_SMOKE_REPAIRED_BUNDLE to check it"
    upload_repaired(api, target_id, repaired)
    link_and_check(api, target_id, item)
    return f"{summary}; the repaired version waits for review"


def main() -> int:
    token = os.environ.get("TESSA_SMOKE_TOKEN")
    target_id = os.environ.get("TESSA_SMOKE_TARGET_ID")
    if not token or not target_id:
        print("set TESSA_SMOKE_TOKEN and TESSA_SMOKE_TARGET_ID", file=sys.stderr)
        return 2
    folder = os.environ.get("TESSA_SMOKE_REPAIRED_BUNDLE")
    repaired = Path(folder) if folder else None
    if repaired is not None and not (repaired / "manifest.yaml").is_file():
        print(f"FAIL {repaired} has no manifest.yaml")
        return 1
    try:
        detail = walk(Api(token), target_id, repaired)
    except SmokeFailure as failure:
        print(f"FAIL {failure}")
        return 1
    except (urllib.error.URLError, OSError) as failure:
        print(f"FAIL the API did not answer: {failure}")
        return 1
    print(f"PASS {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
