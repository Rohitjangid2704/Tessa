import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from tessa_api.db.models import RunRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import RunKind, RunStatus, RunTrigger
from tessa_api.schemas.mutants import DeployedMarker
from tessa_api.schemas.runs import RunConfigSnapshot
from tessa_api.services.hello import zero_run_counters
from tessa_worker.activities.mutation_models import MARKER_REASON_MAX_CHARS
from tessa_worker.activities.run_marker import (
    MARKER_UNREACHABLE,
    NO_ADDRESS_REASON,
    RunMarkerActivities,
    check_run_marker,
    clipped_reason,
)
from tessa_worker.activities.run_models import VerifyRunMarkerInput, VerifyRunMarkerResult
from tessa_worker.mutation.marker import MarkerUnreachableError
from tests.adapters.support import RegisteredTarget

PREVIEW = "https://pr-42.preview.test"
MARKER = DeployedMarker(path="/__qa/build", expected_text="9fceb02d")
MARKER_URL = f"{PREVIEW}/__qa/build"


@respx.mock
async def test_a_marker_with_the_expected_text_is_ok() -> None:
    route = respx.get(MARKER_URL).respond(200, text="build 9fceb02d0ae598e9")
    result = await check_run_marker(MARKER, PREVIEW)
    assert (result.checked, result.ok, result.reason) == (True, True, None)
    assert route.call_count == 1


@respx.mock
async def test_a_marker_without_the_expected_text_names_the_route() -> None:
    respx.get(MARKER_URL).respond(200, text="build 1111111")
    result = await check_run_marker(MARKER, PREVIEW)
    assert result.ok is False
    assert result.reason is not None
    assert "/__qa/build" in result.reason
    assert "expected text" in result.reason


@respx.mock
async def test_a_marker_route_that_answers_an_error_status_is_a_mismatch() -> None:
    respx.get(MARKER_URL).respond(404)
    result = await check_run_marker(MARKER, PREVIEW)
    assert result.ok is False
    assert result.reason is not None
    assert "HTTP 404" in result.reason


@respx.mock
async def test_an_unreachable_address_raises_so_the_activity_can_retry() -> None:
    respx.get(MARKER_URL).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(MarkerUnreachableError, match="/__qa/build"):
        await check_run_marker(MARKER, PREVIEW)


@respx.mock
async def test_a_trailing_slash_on_the_address_does_not_double_the_slash() -> None:
    route = respx.get(MARKER_URL).respond(200, text="9fceb02d")
    assert (await check_run_marker(MARKER, f"{PREVIEW}/")).ok is True
    assert route.call_count == 1


async def test_no_address_is_a_failed_check_without_a_request() -> None:
    result = await check_run_marker(MARKER, None)
    assert (result.checked, result.ok, result.reason) == (True, False, NO_ADDRESS_REASON)


def test_a_long_reason_is_clipped() -> None:
    clipped = clipped_reason("x" * (MARKER_REASON_MAX_CHARS + 50))
    assert clipped is not None
    assert len(clipped) == MARKER_REASON_MAX_CHARS
    assert clipped.endswith("...")
    assert clipped_reason(None) is None
    assert clipped_reason("short") == "short"


def snapshot_document(**update: Any) -> dict[str, Any]:
    snapshot = RunConfigSnapshot(
        bundle_id=None,
        bundle_version=None,
        bundle_hash=None,
        seed_hash=None,
        clock=None,
        models=None,
        probe_bank_version=None,
        prompt_template_versions={},
        scenario_versions={},
    )
    return snapshot.model_copy(update=update).model_dump(mode="json")


async def add_run(registered: RegisteredTarget, document: dict[str, Any]) -> uuid.UUID:
    run_id = new_id()
    async with registered.session_factory() as session:
        session.add(
            RunRow(
                id=run_id,
                kind=RunKind.suite,
                target_id=registered.target_id,
                bundle_id=registered.bundle_id,
                status=RunStatus.queued,
                trigger=RunTrigger.manual,
                config_snapshot=document,
                budget={"max_usd": 1.0, "max_minutes": 1},
                counters=zero_run_counters().model_dump(mode="json"),
                workflow_id=f"execute-run-{run_id}",
                created_by=registered.user_id,
            )
        )
        await session.commit()
    return run_id


class Wire:
    def __init__(self, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.answer = answer
        self.urls: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        return self.answer(request)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))


def activities_for(registered: RegisteredTarget, wire: Wire) -> RunMarkerActivities:
    return RunMarkerActivities(registered.session_factory, registered.vault, wire.client)


async def verify(activities: RunMarkerActivities, run_id: uuid.UUID) -> VerifyRunMarkerResult:
    result: VerifyRunMarkerResult = await ActivityEnvironment().run(
        activities.verify_run_marker, VerifyRunMarkerInput(run_id=run_id)
    )
    return result


async def test_a_run_without_a_marker_checks_nothing(registered: RegisteredTarget) -> None:
    wire = Wire(lambda request: httpx.Response(500))
    run_id = await add_run(registered, snapshot_document(base_url_override=PREVIEW))
    result = await verify(activities_for(registered, wire), run_id)
    assert (result.checked, result.ok) == (False, True)
    assert wire.urls == []


async def test_the_marker_is_read_on_the_override_when_the_run_has_one(
    registered: RegisteredTarget,
) -> None:
    wire = Wire(lambda request: httpx.Response(200, text="9fceb02d"))
    run_id = await add_run(registered, snapshot_document(base_url_override=PREVIEW, marker=MARKER))
    result = await verify(activities_for(registered, wire), run_id)
    assert (result.checked, result.ok) == (True, True)
    assert wire.urls == [MARKER_URL]


async def test_the_marker_is_read_on_the_target_address_when_there_is_no_override(
    registered: RegisteredTarget,
) -> None:
    wire = Wire(lambda request: httpx.Response(200, text="9fceb02d"))
    run_id = await add_run(registered, snapshot_document(marker=MARKER))
    result = await verify(activities_for(registered, wire), run_id)
    assert result.ok is True
    assert wire.urls == [f"{registered.running.base_url.rstrip('/')}/__qa/build"]


async def test_a_wrong_build_is_reported_with_the_reason(registered: RegisteredTarget) -> None:
    wire = Wire(lambda request: httpx.Response(200, text="another build"))
    run_id = await add_run(registered, snapshot_document(base_url_override=PREVIEW, marker=MARKER))
    result = await verify(activities_for(registered, wire), run_id)
    assert result.ok is False
    assert result.reason is not None
    assert "expected text" in result.reason


async def test_an_unreachable_deployment_fails_the_activity_with_a_retryable_error(
    registered: RegisteredTarget,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    run_id = await add_run(registered, snapshot_document(base_url_override=PREVIEW, marker=MARKER))
    with pytest.raises(ApplicationError) as caught:
        await verify(activities_for(registered, Wire(refuse)), run_id)
    assert caught.value.type == MARKER_UNREACHABLE
    assert caught.value.non_retryable is False
