from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from tessa_api.errors import ApiError
from tessa_api.schemas.common import ErrorDetail
from tessa_api.schemas.gate import DEFAULT_GATE_POLICY, GatePolicy

WAIVER_DEFAULT_DAYS: Final = 90
WAIVER_MAX_DAYS: Final = 365


def effective_policy(raw: Mapping[str, Any] | GatePolicy | None) -> GatePolicy:
    if raw is None:
        return DEFAULT_GATE_POLICY
    if isinstance(raw, GatePolicy):
        return raw
    return GatePolicy.model_validate(raw)


def waiver_is_valid(waiver_expires_at: datetime | None, now: datetime) -> bool:
    return waiver_expires_at is not None and waiver_expires_at > now


def default_waiver_expiry(now: datetime) -> datetime:
    return now + timedelta(days=WAIVER_DEFAULT_DAYS)


def waiver_expiry_invalid(message: str) -> ApiError:
    detail = ErrorDetail(
        loc=["body", "waiver_expires_at"], code="waiver_expiry_invalid", message=message
    )
    return ApiError(422, "validation_failed", "Request validation failed", [detail])


def checked_waiver_expiry(requested: datetime | None, now: datetime) -> datetime:
    if requested is None:
        return default_waiver_expiry(now)
    if requested <= now:
        raise waiver_expiry_invalid("The waiver must end in the future")
    if requested > now + timedelta(days=WAIVER_MAX_DAYS):
        raise waiver_expiry_invalid(f"A waiver may last at most {WAIVER_MAX_DAYS} days")
    return requested
