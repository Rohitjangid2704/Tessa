from fastapi import APIRouter, Request

from tessa_api.deps import MemberUser, SettingsDep, ViewerUser
from tessa_api.errors import ApiError, error_responses
from tessa_api.schemas.demo import DemoRead
from tessa_api.services.demo import DemoRunner, demo_available

router = APIRouter(tags=["demo"])


def runner_of(request: Request) -> DemoRunner:
    runner: DemoRunner | None = getattr(request.app.state, "demo_runner", None)
    if runner is None:
        runner = DemoRunner()
        request.app.state.demo_runner = runner
    return runner


@router.get(
    "/demo",
    response_model=DemoRead,
    summary="Read the state of the demo",
    responses=error_responses(401, 403),
)
async def read_demo(request: Request, user: ViewerUser, settings: SettingsDep) -> DemoRead:
    return runner_of(request).read(settings)


@router.post(
    "/demo",
    status_code=202,
    response_model=DemoRead,
    summary="Create the demo target, upload its bundle, run the suite and file the finding",
    responses=error_responses(401, 403, 409),
)
async def start_demo(request: Request, user: MemberUser, settings: SettingsDep) -> DemoRead:
    if not demo_available(settings):
        raise ApiError(409, "demo_unavailable", "This Tessa has no demo app configured")
    runner = runner_of(request)
    runner.start(request.app, settings, user)
    return runner.read(settings)
