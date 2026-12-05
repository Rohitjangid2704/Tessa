import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from tessa_api.db.models import FindingRow
from tessa_api.schemas.common import format_timestamp
from tessa_api.services.findings.lifecycle import Changes

OVERRIDE_KEY: Final = "base_url_override"
COMMIT_KEY: Final = "commit_sha"

PassOutcome = Literal["resolve", "verify"]


@dataclass(frozen=True, slots=True)
class RunOrigin:
    override: str | None
    commit_sha: str | None


def outcome_of_passing_run(snapshot_override: str | None) -> PassOutcome:
    if snapshot_override is not None and snapshot_override.strip():
        return "verify"
    return "resolve"


def snapshot_text(snapshot: Mapping[str, Any] | None, key: str) -> str | None:
    if snapshot is None:
        return None
    value = snapshot.get(key)
    if not isinstance(value, str):
        return None
    return value.strip() or None


def run_origin(snapshot: Mapping[str, Any] | None) -> RunOrigin:
    return RunOrigin(
        override=snapshot_text(snapshot, OVERRIDE_KEY),
        commit_sha=snapshot_text(snapshot, COMMIT_KEY),
    )


def shown_time(value: datetime | None) -> str | None:
    return None if value is None else format_timestamp(value)


def record_verification(
    row: FindingRow, run_id: uuid.UUID, origin: RunOrigin, now: datetime
) -> Changes:
    changes: Changes = {"verified_at": (shown_time(row.verified_at), format_timestamp(now))}
    if row.verified_commit != origin.commit_sha:
        changes["verified_commit"] = (row.verified_commit, origin.commit_sha)
    if row.verified_url != origin.override:
        changes["verified_url"] = (row.verified_url, origin.override)
    row.verified_commit = origin.commit_sha
    row.verified_run_id = run_id
    row.verified_at = now
    row.verified_url = origin.override
    return changes


def clear_verification(row: FindingRow) -> Changes:
    changes: Changes = {}
    if row.verified_commit is not None:
        changes["verified_commit"] = (row.verified_commit, None)
    if row.verified_at is not None:
        changes["verified_at"] = (format_timestamp(row.verified_at), None)
    if row.verified_url is not None:
        changes["verified_url"] = (row.verified_url, None)
    row.verified_commit = None
    row.verified_run_id = None
    row.verified_at = None
    row.verified_url = None
    return changes
