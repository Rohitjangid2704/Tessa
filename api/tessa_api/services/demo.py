import asyncio
import io
import re
import time
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from fastapi import FastAPI

from tessa_api.auth.jwt import encode_api_token
from tessa_api.db.models import User
from tessa_api.schemas.demo import DemoRead, DemoState, DemoStep, DemoStepStatus
from tessa_api.settings import Settings

API_BASE = "http://tessa.internal/api/v1"
TARGET_NAME = "Demo hotel"
FAILING_SCENARIO_KEY = "demo-dirty-filter"
SCENARIO_KEYS = (
    FAILING_SCENARIO_KEY,
    "demo-create-issue",
    "demo-open-issues-chat",
    "demo-browser-login",
    "demo-room-rate",
    "demo-dirty-cases",
)
TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "canceled", "budget_exceeded"})
TOKEN_LINE = re.compile(r"^target_token:.*$", re.MULTILINE)
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
TOKEN_TTL_SECONDS = 7200
REQUEST_TIMEOUT_SECONDS = 60.0
DEMO_APP_TIMEOUT_SECONDS = 10.0
HEALTH_WAIT_SECONDS = 60.0
ORACLE_WAIT_SECONDS = 90.0
REVIEW_WAIT_SECONDS = 600.0
RUN_WAIT_SECONDS = 1500.0
POLL_SECONDS = 2.0
STEPS = (
    ("target", "Create the demo target"),
    ("bundle", "Upload the demo bundle"),
    ("environment", "Fill in the environment"),
    ("health", "Check that the app answers"),
    ("oracles", "Approve the reference queries"),
    ("scenarios", "Review the scenarios"),
    ("seed", "Reset the seed data"),
    ("run", "Run the tests"),
    ("finding", "Find the defect"),
)


class DemoFailure(Exception):
    pass


def zip_bundle(bundle_dir: Path, target_token: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(bundle_dir.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(bundle_dir).as_posix()
            content = path.read_bytes()
            if relative == "manifest.yaml":
                text = content.decode("utf-8")
                content = TOKEN_LINE.sub(f"target_token: {target_token}", text, count=1).encode()
            info = zipfile.ZipInfo(f"tessa/{relative}", date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return buffer.getvalue()


def demo_available(settings: Settings) -> bool:
    return bool(settings.demo_url) and settings.demo_bundle_dir.is_dir()


def fresh_steps() -> list[DemoStep]:
    return [
        DemoStep(key=key, title=title, status=DemoStepStatus.pending, detail="")
        for key, title in STEPS
    ]


class DemoRunner:
    """Walks the core loop against the demo app, with the same steps as deploy/smoke/core_loop.py,
    in process and as the user who pressed the button."""

    def __init__(self) -> None:
        self.state = DemoState.idle
        self.steps = fresh_steps()
        self.target_id: UUID | None = None
        self.run_id: UUID | None = None
        self.finding_id: UUID | None = None
        self.error: str | None = None
        self.task: asyncio.Task[None] | None = None

    def read(self, settings: Settings) -> DemoRead:
        return DemoRead(
            available=demo_available(settings),
            state=self.state,
            steps=[step.model_copy() for step in self.steps],
            target_id=self.target_id,
            run_id=self.run_id,
            finding_id=self.finding_id,
            error=self.error,
        )

    def start(self, app: FastAPI, settings: Settings, user: User) -> None:
        if self.state is DemoState.running:
            return
        self.steps = fresh_steps()
        self.target_id = None
        self.run_id = None
        self.finding_id = None
        self.error = None
        self.state = DemoState.running
        token = encode_api_token(settings, user.id, user.email, user.role, TOKEN_TTL_SECONDS)
        self.task = asyncio.create_task(self.walk(app, settings, token))

    async def walk(self, app: FastAPI, settings: Settings, token: str) -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=API_BASE,
            headers={"Authorization": f"Bearer {token}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        ) as client:
            try:
                await DemoWalk(client, settings, self).run()
            except DemoFailure as failure:
                self.fail(str(failure))
            except Exception as error:
                self.fail(f"{type(error).__name__}: {error}")
            else:
                self.state = DemoState.finished

    def fail(self, message: str) -> None:
        self.error = message
        self.state = DemoState.failed
        for step in self.steps:
            if step.status is DemoStepStatus.running:
                step.status = DemoStepStatus.failed
                step.detail = message

    def step(self, key: str) -> DemoStep:
        return next(step for step in self.steps if step.key == key)


class DemoWalk:
    def __init__(self, client: httpx.AsyncClient, settings: Settings, runner: DemoRunner) -> None:
        self.client = client
        self.settings = settings
        self.runner = runner
        self.target_name = TARGET_NAME
        self.target_token = ""
        self.bundle_id = ""
        self.plan_id = ""
        self.scenario_ids: dict[str, str] = {}

    async def run(self) -> None:
        actions: list[tuple[str, Callable[[], Awaitable[str]]]] = [
            ("target", self.create_target),
            ("bundle", self.upload_bundle),
            ("environment", self.set_environment),
            ("health", self.health_checks),
            ("oracles", self.approve_oracles),
            ("scenarios", self.review_scenarios),
            ("seed", self.reset_seed),
            ("run", self.run_suite),
            ("finding", self.find_finding),
        ]
        for key, action in actions:
            step = self.runner.step(key)
            step.status = DemoStepStatus.running
            step.detail = await action()
            step.status = DemoStepStatus.done

    @property
    def target_id(self) -> str:
        return str(self.runner.target_id)

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            raise DemoFailure(message)

    def ok(self, response: httpx.Response, *statuses: int) -> Any:
        if response.status_code not in statuses:
            raise DemoFailure(
                f"{response.request.method} {response.request.url.path} answered "
                f"{response.status_code}: {response.text[:300]}"
            )
        return response.json() if response.content else None

    def idempotent(self) -> dict[str, str]:
        return {"Idempotency-Key": f"demo-{uuid.uuid4()}"}

    async def until(
        self,
        fetch: Callable[[], Awaitable[Any]],
        done: Callable[[Any], bool],
        seconds: float,
        what: str,
    ) -> Any:
        deadline = time.monotonic() + seconds
        while True:
            value = await fetch()
            if done(value):
                return value
            self.check(time.monotonic() < deadline, f"{what} did not finish in {int(seconds)}s")
            await asyncio.sleep(POLL_SECONDS)

    async def create_target(self) -> str:
        existing = self.ok(await self.client.get("/targets", params={"q": TARGET_NAME}), 200)
        taken = sum(1 for item in existing["items"] if item["name"].startswith(TARGET_NAME))
        if taken:
            self.target_name = f"{TARGET_NAME} {taken + 1}"
        body = {"name": self.target_name, "app_kind": "llm_assistant", "tier": "qa"}
        target = self.ok(await self.client.post("/targets", json=body), 201)
        self.runner.target_id = UUID(target["id"])
        self.target_token = target["target_token"]
        return self.target_name

    async def upload_bundle(self) -> str:
        archive = zip_bundle(self.settings.demo_bundle_dir, self.target_token)
        response = await self.client.post(
            "/bundles",
            headers=self.idempotent(),
            files={"file": ("tessa.zip", archive, "application/zip")},
            data={"target_id": self.target_id, "note": "demo"},
        )
        bundle = self.ok(response, 201)["bundle"]
        self.bundle_id = bundle["id"]
        self.check(
            bundle["validation_status"] == "valid",
            f"the demo bundle is invalid: {bundle['errors'][:3]}",
        )
        return (
            f"valid, completeness {bundle['completeness']['score']}, "
            f"{bundle['scenarios_imported']} scenarios"
        )

    async def set_environment(self) -> str:
        async with httpx.AsyncClient(timeout=DEMO_APP_TIMEOUT_SECONDS) as plain:
            try:
                described = await plain.get(f"{self.settings.demo_url}/qa/environment")
            except httpx.HTTPError as error:
                raise DemoFailure(f"the demo app does not answer: {error}") from error
        values = self.ok(described, 200)
        page = self.ok(
            await self.client.patch(f"/targets/{self.target_id}/environment", json={"set": values}),
            200,
        )
        missing = [item["name"] for item in page["items"] if not item["has_value"]]
        self.check(not missing, f"variables without a value: {missing}")
        return f"{len(page['items'])} values set"

    async def health_checks(self) -> str:
        async def fetch() -> dict[str, Any]:
            health = self.ok(
                await self.client.post(f"/targets/{self.target_id}/health-checks", json={}),
                200,
                202,
            )
            if not health or "interfaces" not in health:
                health = self.ok(await self.client.get(f"/targets/{self.target_id}/health"), 200)
            return dict(health)

        health = await self.until(
            fetch,
            lambda value: all(item["status"] == "ok" for item in value["interfaces"]),
            HEALTH_WAIT_SECONDS,
            "the health check",
        )
        return ", ".join(f"{item['interface_id']} ok" for item in health["interfaces"])

    async def approve_oracles(self) -> str:
        page = self.ok(
            await self.client.get(
                "/oracle-templates", params={"target_id": self.target_id, "limit": 50}
            ),
            200,
        )
        templates = [item for item in page["items"] if item["bundle_id"] == self.bundle_id]
        self.check(bool(templates), "the bundle has no reference queries")
        for template in templates:
            params = (
                {"description": "nothing"} if template["name"] == "issue_by_description" else {}
            )
            started = self.ok(
                await self.client.post(
                    f"/oracle-templates/{template['id']}/runs",
                    headers=self.idempotent(),
                    json={"params": params},
                ),
                200,
                202,
            )

            async def fetch(result_id: str = started["id"]) -> dict[str, Any]:
                return dict(self.ok(await self.client.get(f"/oracle-results/{result_id}"), 200))

            result = await self.until(
                fetch,
                lambda value: value["status"] not in ("pending", "running", "queued"),
                ORACLE_WAIT_SECONDS,
                f"the query {template['name']}",
            )
            self.check(result["status"] == "ok", f"query {template['name']}: {result['error']}")
            self.ok(
                await self.client.put(
                    f"/oracle-templates/{template['id']}/approval",
                    json={"approved": True, "oracle_result_id": result["id"]},
                ),
                200,
            )
        return f"{len(templates)} queries approved"

    async def review_scenarios(self) -> str:
        scenarios = self.ok(
            await self.client.get("/scenarios", params={"target_id": self.target_id, "limit": 100}),
            200,
        )
        for item in scenarios["items"]:
            detail = self.ok(await self.client.get(f"/scenarios/{item['id']}"), 200)
            key = (detail.get("parsed") or {}).get("id")
            if key in SCENARIO_KEYS:
                self.scenario_ids[key] = item["id"]
        missing = [key for key in SCENARIO_KEYS if key not in self.scenario_ids]
        self.check(not missing, f"scenarios not found: {missing}")
        for key, scenario_id in self.scenario_ids.items():

            async def fetch(scenario_id: str = scenario_id) -> dict[str, Any]:
                return dict(self.ok(await self.client.get(f"/scenarios/{scenario_id}"), 200))

            scenario = await self.until(
                fetch,
                lambda value: value["status"] not in ("draft", "validating"),
                REVIEW_WAIT_SECONDS,
                f"the dry run of {key}",
            )
            self.check(scenario["status"] == "in_review", f"{key} is {scenario['status']}")
            reviewed = self.ok(
                await self.client.post(
                    f"/scenarios/{scenario_id}/review",
                    json={"decision": "accept", "note": "demo"},
                ),
                200,
            )
            self.check(reviewed["status"] == "accepted", f"{key} review gave {reviewed['status']}")
        return f"{len(self.scenario_ids)} scenarios accepted"

    async def follow_run(self, run_id: str) -> dict[str, Any]:
        async def fetch() -> dict[str, Any]:
            return dict(self.ok(await self.client.get(f"/runs/{run_id}"), 200))

        return dict(
            await self.until(
                fetch,
                lambda run: run["status"] in TERMINAL_RUN_STATUSES,
                RUN_WAIT_SECONDS,
                "the run",
            )
        )

    async def reset_seed(self) -> str:
        handle = self.ok(
            await self.client.post(
                f"/targets/{self.target_id}/seeds/reset",
                headers=self.idempotent(),
                json={"confirm_target_name": self.target_name},
            ),
            202,
        )
        run = await self.follow_run(handle["run_id"])
        self.check(run["status"] == "completed", f"the seed run ended {run['status']}")
        return "seed data restored"

    async def run_suite(self) -> str:
        catalog = self.ok(
            await self.client.get("/catalog", params={"target_id": self.target_id}), 200
        )
        features = [item["feature_id"] for area in catalog["areas"] for item in area["items"]]
        selection = {
            "feature_ids": features,
            "roles": ["staff"],
            "interface_mode": "both",
            "depth": "smoke",
            "k": 1,
        }
        plan = self.ok(
            await self.client.post(
                "/plans",
                headers=self.idempotent(),
                json={
                    "target_id": self.target_id,
                    "saved": True,
                    "name": "Demo",
                    "selection": selection,
                },
            ),
            201,
        )
        self.plan_id = plan["id"]
        handle = self.ok(
            await self.client.post(
                "/runs",
                headers=self.idempotent(),
                json={"plan_id": self.plan_id, "reset_seed": True},
            ),
            202,
        )
        self.runner.run_id = UUID(handle["run_id"])
        run = await self.follow_run(handle["run_id"])
        self.check(run["status"] == "completed", f"the run ended {run['status']}")
        return f"{plan['cells_total']} cells, run completed"

    async def find_finding(self) -> str:
        page = self.ok(
            await self.client.get(
                "/findings",
                params={
                    "target_id": self.target_id,
                    "scenario_id": self.scenario_ids[FAILING_SCENARIO_KEY],
                },
            ),
            200,
        )
        self.check(bool(page["items"]), "the run filed no finding")
        finding = page["items"][0]
        self.runner.finding_id = UUID(finding["id"])
        return str(finding["title"])
