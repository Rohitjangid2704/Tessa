from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import SecretStr

from tessa_api.db.models import BundleRow
from tessa_api.errors import ApiError
from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.mutants import DeployedMarker
from tessa_api.schemas.runs import RunConfigSnapshot, RunCreate
from tessa_api.services.production_url import matches_production_pattern
from tessa_api.services.run_guard import ProductionAssessment
from tessa_api.services.vault import Vault
from tessa_api.settings import Settings

OVERRIDE_LOCATION: list[str | int] = ["body", "base_url_override"]
OVERLAY_LOCATION = ("body", "environment_overlay")
OVERRIDE_NOT_ALLOWED = "override_not_allowed"
OVERLAY_UNKNOWN_VARIABLE = "overlay_unknown_variable"


@dataclass(frozen=True, slots=True)
class PreviewSetup:
    base_url_override: str | None = None
    marker: DeployedMarker | None = None
    commit_sha: str | None = None
    overlay_names: tuple[str, ...] = ()
    encrypted_overlay: dict[str, str] | None = None

    def apply(self, snapshot: RunConfigSnapshot) -> RunConfigSnapshot:
        return snapshot.model_copy(
            update={
                "base_url_override": self.base_url_override,
                "marker": self.marker,
                "commit_sha": self.commit_sha,
                "environment_overlay_names": list(self.overlay_names) or None,
            }
        )


NO_PREVIEW = PreviewSetup()


def override_not_allowed(message: str) -> ApiError:
    return ApiError(
        422,
        OVERRIDE_NOT_ALLOWED,
        message,
        [ErrorDetail(loc=OVERRIDE_LOCATION, code=OVERRIDE_NOT_ALLOWED, message=message)],
    )


def ensure_override_allowed(
    settings: Settings, override: str, assessment: ProductionAssessment
) -> None:
    if matches_production_pattern(settings, override):
        raise override_not_allowed(
            "The address matches a production URL pattern; a run never aims at production "
            "through an override"
        )
    if assessment.blocked:
        raise override_not_allowed(
            "The target is a production target and an admin has not enabled allow_production, "
            "so no override is accepted"
        )


def declared_names(bundle: BundleRow) -> frozenset[str]:
    if bundle.manifest is None:
        return frozenset()
    manifest = BundleManifest.model_validate(bundle.manifest)
    return frozenset(variable.name for variable in manifest.environment)


def ensure_overlay_declared(bundle: BundleRow, overlay: Mapping[str, str]) -> None:
    declared = declared_names(bundle)
    unknown = sorted(name for name in overlay if name not in declared)
    if not unknown:
        return
    raise ApiError(
        422,
        OVERLAY_UNKNOWN_VARIABLE,
        "The overlay names variables the bundle does not declare",
        [
            ErrorDetail(
                loc=[*OVERLAY_LOCATION, name],
                code=OVERLAY_UNKNOWN_VARIABLE,
                message="The bundle of the run does not declare this variable",
            )
            for name in unknown
        ],
    )


def encrypt_overlay(vault: Vault, overlay: Mapping[str, str]) -> dict[str, str]:
    return {name: vault.encrypt(value).decode("ascii") for name, value in overlay.items()}


def decrypt_overlay(vault: Vault, stored: Mapping[str, str]) -> dict[str, SecretStr]:
    return {name: vault.decrypt(token.encode("ascii")) for name, token in stored.items()}


def build_preview_setup(
    settings: Settings,
    vault: Vault,
    body: RunCreate,
    bundle: BundleRow,
    assessment: ProductionAssessment,
) -> PreviewSetup:
    if body.base_url_override is not None:
        ensure_override_allowed(settings, body.base_url_override, assessment)
    overlay = body.environment_overlay
    if overlay:
        ensure_overlay_declared(bundle, overlay)
    return PreviewSetup(
        base_url_override=body.base_url_override,
        marker=body.marker,
        commit_sha=body.commit_sha,
        overlay_names=tuple(sorted(overlay)) if overlay else (),
        encrypted_overlay=encrypt_overlay(vault, overlay) if overlay else None,
    )
