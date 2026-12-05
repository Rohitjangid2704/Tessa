"""The adapter opener of the command line: `RegistryAdapterOpener` without a database.

The platform opener reads the manifest of the run's bundle and the environment of its target from
Postgres and applies the run's base URL override. Here the manifest comes from the `LocalBundle`,
and the environment (override already applied by `load_local_environment`) is handed in. Everything
after that, the adapter context, the refusal rules and the mapping of failures to
`AdapterOpenError` and `SkipReason`, is the same as the platform's.
"""

import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.enums import AdapterKind, SkipReason
from tessa_worker.activities.drive_ports import (
    AdapterOpenError,
    AdapterOpenRequest,
    OpenedAdapter,
)
from tessa_worker.adapters.auth import ResolvedEnvironment
from tessa_worker.adapters.base import Adapter
from tessa_worker.adapters.browser import BrowserRuntime
from tessa_worker.adapters.context import (
    AdapterContext,
    AdapterLimits,
    RunScope,
    build_adapter_context,
)
from tessa_worker.adapters.errors import AdapterRefusedError, UnsupportedAdapterError
from tessa_worker.adapters.registry import AdapterRegistry, default_registry
from tessa_worker.checks.internal_ids import build_tier0_context
from tessa_worker.cli.bundle_loader import LocalBundle
from tessa_worker.settings import WorkerSettings

logger = logging.getLogger("tessa_worker.cli")

DEFAULT_DATA_DIR_NAME = "tessa-local"


def default_data_dir() -> Path:
    return Path(tempfile.gettempdir()) / DEFAULT_DATA_DIR_NAME


@dataclass(frozen=True)
class LocalEngineSettings:
    """The few settings the engine reads, with the defaults of `worker/.env.example`.

    `WorkerSettings` has required fields without defaults (database URL, vault key, Temporal
    address and more) and reads them from the environment, so it cannot be built on a machine that
    runs only the command line. This class carries just the attributes that the adapters, the
    browser runtime, the oracles and the seed runners read, under the same names, and
    `as_worker_settings` hands it to code that is typed for `WorkerSettings`.
    """

    step_max_payload_bytes: int = 262144
    ws_adapter_max_messages: int = 200
    browser_max_contexts: int = 4
    browser_headless: bool = True
    data_dir: Path = field(default_factory=default_data_dir)
    live_grid_max_fps: int = 4
    live_grid_quality: int = 60
    live_grid_max_width: int = 640
    live_focus_max_fps: int = 10
    live_focus_quality: int = 75
    live_focus_max_width: int = 1280
    scenario_timeout_seconds: int = 300
    oracle_statement_timeout_ms: int = 10000
    oracle_max_rows: int = 200
    seed_script_timeout_seconds: int = 300


def as_worker_settings(settings: LocalEngineSettings) -> WorkerSettings:
    return cast(WorkerSettings, settings)


def build_local_registry() -> AdapterRegistry:
    """The registry of the built-in http, sse, websocket and graphql adapters."""
    return default_registry()


async def start_local_browser_runtime(settings: LocalEngineSettings) -> BrowserRuntime | None:
    """Start the browser host for browser interfaces; None when Chromium cannot be started.

    There is no live uplink on the command line, so no frames are sent anywhere. The caller owns
    the runtime and calls `stop()` on it when the run is over.
    """
    runtime = BrowserRuntime(as_worker_settings(settings), uplink=None)
    try:
        report = await runtime.start()
    except Exception as error:
        logger.error("browser_runtime_unavailable", extra={"error": type(error).__name__})
        await runtime.stop()
        return None
    logger.info("browser_runtime_started", extra={"sweep": str(report)})
    return runtime


class LocalAdapterOpener:
    def __init__(
        self,
        bundle: LocalBundle,
        environment: ResolvedEnvironment,
        settings: LocalEngineSettings,
        registry: AdapterRegistry,
        browser: BrowserRuntime | None = None,
    ) -> None:
        self.bundle = bundle
        self.environment = environment
        self.settings = settings
        self.registry = registry
        self.browser = browser

    async def open(self, request: AdapterOpenRequest) -> OpenedAdapter:
        manifest = self.bundle.manifest
        redactor = self.environment.new_redactor()
        try:
            context = build_adapter_context(
                manifest,
                self.environment,
                request.role,
                request.interface_id,
                AdapterLimits.from_settings(
                    as_worker_settings(self.settings), request.step_timeout_seconds
                ),
                scope=RunScope.for_run(request.read_only),
                needs_network=self.needs_network(manifest, request.interface_id),
            )
            adapter = await self.open_adapter(request, context)
        except AdapterRefusedError as error:
            raise AdapterOpenError(
                redactor.redact_text(str(error)), SkipReason.adapter_unsupported
            ) from None
        except UnsupportedAdapterError as error:
            raise AdapterOpenError(
                f"{type(error).__name__}: {redactor.redact_text(str(error))}",
                SkipReason.adapter_unsupported,
            ) from None
        except Exception as error:
            raise AdapterOpenError(
                f"{type(error).__name__}: {redactor.redact_text(str(error))}"
            ) from None
        return OpenedAdapter(
            adapter=adapter,
            redact=context.redactor.redact_text,
            tier0_context=build_tier0_context(manifest),
        )

    def needs_network(self, manifest: BundleManifest, interface_id: str) -> bool:
        declared = next((item for item in manifest.interfaces if item.id == interface_id), None)
        return self.registry.needs_network(None if declared is None else declared.kind)

    async def open_adapter(self, request: AdapterOpenRequest, context: AdapterContext) -> Adapter:
        if context.interface.kind is AdapterKind.browser and self.browser is not None:
            return await self.browser.open_adapter(context, request.browser_session_id)
        return await self.registry.open(context)
