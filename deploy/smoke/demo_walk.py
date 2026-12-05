"""Press the "Try the demo" button from a script: start the demo on a running stack and wait for
the finding. The token comes from TESSA_SMOKE_TOKEN, the API address from TESSA_SMOKE_API_URL."""

import os
import sys
import time

import httpx

API_URL = os.environ.get("TESSA_SMOKE_API_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT_SECONDS = float(os.environ.get("TESSA_SMOKE_DEMO_TIMEOUT", "1800"))
POLL_SECONDS = 5.0


def main() -> int:
    token = os.environ.get("TESSA_SMOKE_TOKEN")
    if not token:
        print("set TESSA_SMOKE_TOKEN to an API token", file=sys.stderr)
        return 2
    client = httpx.Client(
        base_url=f"{API_URL}/api/v1", headers={"Authorization": f"Bearer {token}"}, timeout=60
    )
    started = client.post("/demo")
    if started.status_code != 202:
        print(f"FAIL start: {started.status_code} {started.text[:300]}")
        return 1
    deadline = time.monotonic() + TIMEOUT_SECONDS
    shown: dict[str, str] = {}
    while time.monotonic() < deadline:
        demo = client.get("/demo").json()
        for step in demo["steps"]:
            if shown.get(step["key"]) != step["status"]:
                shown[step["key"]] = step["status"]
                print(f"{step['status']:8} {step['title']} {step['detail']}", flush=True)
        if demo["state"] == "finished":
            finding = client.get(f"/findings/{demo['finding_id']}")
            if finding.status_code != 200:
                print(f"FAIL finding: {finding.status_code}")
                return 1
            print(f"demo PASSED: finding '{finding.json()['title']}' on run {demo['run_id']}")
            return 0
        if demo["state"] == "failed":
            print(f"demo FAILED: {demo['error']}")
            return 1
        time.sleep(POLL_SECONDS)
    print(f"demo FAILED: not finished in {TIMEOUT_SECONDS:.0f}s")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
