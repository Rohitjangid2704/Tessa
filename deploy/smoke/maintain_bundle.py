"""Check what the bundle-refresh routine depends on, against a running stack: the bundle watch of a
target names a source commit and the repository paths to watch, and the running demo has a route
that the latest bundle does not list. Start the demo with TESSA_DEMO_NEW_ROUTE=1 first. The token
comes from TESSA_SMOKE_TOKEN, the target from TESSA_SMOKE_TARGET_ID, the API address from
TESSA_SMOKE_API_URL and the demo address from TESSA_SMOKE_DEMO_URL. Standard library only."""

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

API_URL = os.environ.get("TESSA_SMOKE_API_URL", "http://127.0.0.1:8000").rstrip("/")
DEMO_URL = os.environ.get("TESSA_SMOKE_DEMO_URL", "http://127.0.0.1:8600").rstrip("/")
NEW_ROUTE = os.environ.get("TESSA_SMOKE_NEW_ROUTE", "/qa/rooms/availability")
TIMEOUT_SECONDS = 30.0
ABSENT_STATUSES = frozenset({404, 405})
REQUIRED_DEFAULT_GLOBS = ("**/migrations/**", "**/routes/**", "**/routers/**", "openapi.json")


class SmokeFailure(Exception):
    pass


def fetch(url: str, token: str | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request(url)
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return int(response.status), bytes(response.read())
    except urllib.error.HTTPError as error:
        return int(error.code), bytes(error.read())
    except urllib.error.URLError as error:
        raise SmokeFailure(f"cannot reach {url}: {error.reason}") from error


def api_json(path: str, token: str) -> Any:
    status, body = fetch(f"{API_URL}/api/v1{path}", token)
    if status != 200:
        raise SmokeFailure(f"GET {path} answered {status}: {body[:300].decode('utf-8', 'replace')}")
    return json.loads(body)


def check_watch(watch: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if watch.get("bundle_id") is None:
        problems.append("the target has no valid bundle")
    if not watch.get("source_commit"):
        problems.append(
            "the latest bundle records no source commit; write it with /tessa:discover from a "
            "committed checkout so that the routine knows where to start"
        )
    globs = watch.get("watch_globs") or []
    missing = [glob for glob in REQUIRED_DEFAULT_GLOBS if glob not in globs]
    if missing:
        problems.append(f"watch_globs lacks {', '.join(missing)}")
    return problems


def demo_has_route(path: str) -> bool:
    status, _ = fetch(f"{DEMO_URL}{path}")
    return status not in ABSENT_STATUSES


def bundle_lists_route(bundle_id: str, path: str, token: str) -> bool:
    manifest = api_json(f"/bundles/{bundle_id}/files/manifest.yaml", token)
    return path in str(manifest["content"])


def main() -> int:
    token = os.environ.get("TESSA_SMOKE_TOKEN")
    target_id = os.environ.get("TESSA_SMOKE_TARGET_ID")
    if not token or not target_id:
        print("set TESSA_SMOKE_TOKEN and TESSA_SMOKE_TARGET_ID", file=sys.stderr)
        return 2
    try:
        watch = api_json(f"/targets/{target_id}/bundle/watch", token)
        problems = check_watch(watch)
        for problem in problems:
            print(f"FAIL watch: {problem}")
        if problems:
            return 1
        print(
            f"watch: bundle v{watch['bundle_version']} at {watch['source_commit'][:12]}, "
            f"{len(watch['watch_globs'])} paths watched"
        )
        if not demo_has_route(NEW_ROUTE):
            print(
                f"FAIL demo: {NEW_ROUTE} is not served at {DEMO_URL}; start the demo with "
                "TESSA_DEMO_NEW_ROUTE=1"
            )
            return 1
        if bundle_lists_route(str(watch["bundle_id"]), NEW_ROUTE, token):
            print(f"FAIL bundle: the latest bundle already lists {NEW_ROUTE}, nothing is stale")
            return 1
    except SmokeFailure as error:
        print(f"FAIL {error}")
        return 1
    print(f"PASS: the demo serves {NEW_ROUTE}, the latest bundle does not list it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
