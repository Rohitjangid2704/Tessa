from collections.abc import Callable

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from tessa_api.db.models import BundleRow, RunRow
from tessa_api.db.session import SessionFactory
from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.mutants import DeployedMarker
from tessa_api.schemas.runs import RunConfigSnapshot
from tessa_api.services.vault import Vault
from tessa_worker.activities.mutation_models import MARKER_REASON_MAX_CHARS
from tessa_worker.activities.names import VERIFY_RUN_MARKER
from tessa_worker.activities.run_models import VerifyRunMarkerInput, VerifyRunMarkerResult
from tessa_worker.adapters.auth import load_run_environment
from tessa_worker.mutation.marker import MarkerUnreachableError, check_deployed_marker
from tessa_worker.mutation.override import primary_origin

MARKER_UNREACHABLE = "marker_unreachable"
RUN_NOT_FOUND = "run_not_found"
NO_ADDRESS_REASON = "the target has no address to read the marker from"


def clipped_reason(text: str | None) -> str | None:
    if text is None or len(text) <= MARKER_REASON_MAX_CHARS:
        return text
    return f"{text[: MARKER_REASON_MAX_CHARS - 3]}..."


async def check_run_marker(
    marker: DeployedMarker,
    address: str | None,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
) -> VerifyRunMarkerResult:
    if address is None:
        return VerifyRunMarkerResult(checked=True, ok=False, reason=NO_ADDRESS_REASON)
    check = await check_deployed_marker(address, marker, client_factory)
    return VerifyRunMarkerResult(checked=True, ok=check.ok, reason=clipped_reason(check.reason))


class RunMarkerActivities:
    def __init__(
        self,
        session_factory: SessionFactory,
        vault: Vault,
        client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    ) -> None:
        self.session_factory = session_factory
        self.vault = vault
        self.client_factory = client_factory

    @activity.defn(name=VERIFY_RUN_MARKER)
    async def verify_run_marker(self, request: VerifyRunMarkerInput) -> VerifyRunMarkerResult:
        async with self.session_factory() as session:
            run = await session.get(RunRow, request.run_id)
            if run is None:
                raise ApplicationError(
                    f"run {request.run_id} does not exist", type=RUN_NOT_FOUND, non_retryable=True
                )
            marker = RunConfigSnapshot.model_validate(run.config_snapshot).marker
            if marker is None:
                return VerifyRunMarkerResult(checked=False, ok=True, reason=None)
            address = await self.address_of(session, run)
        try:
            return await check_run_marker(marker, address, self.client_factory)
        except MarkerUnreachableError as error:
            raise ApplicationError(str(error), type=MARKER_UNREACHABLE) from None

    async def address_of(self, session: AsyncSession, run: RunRow) -> str | None:
        override = RunConfigSnapshot.model_validate(run.config_snapshot).base_url_override
        if override is not None:
            return override
        bundle = None if run.bundle_id is None else await session.get(BundleRow, run.bundle_id)
        if bundle is None or bundle.manifest is None or run.target_id is None:
            return None
        environment = await load_run_environment(session, self.vault, run.target_id, run.id)
        return primary_origin(BundleManifest.model_validate(bundle.manifest), environment)
