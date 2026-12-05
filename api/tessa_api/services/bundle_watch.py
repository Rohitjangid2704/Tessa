import re
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from tessa_api.schemas.bundle_watch import BundleWatch
from tessa_api.services.bundle_intake import latest_valid_bundle
from tessa_api.services.question_answers import mappings_of
from tessa_api.services.targets import get_target

DEFAULT_WATCH_GLOBS: tuple[str, ...] = (
    "**/migrations/**",
    "**/alembic/**",
    "**/routes/**",
    "**/routers/**",
    "**/api/**",
    "**/urls.py",
    "**/controllers/**",
    "openapi.json",
    "**/openapi*.json",
    "**/schema.prisma",
    "**/*.sql",
)
MANIFEST_GLOB_KEYS: Mapping[str, str] = {"features": "code", "interfaces": "source"}
MAX_MANIFEST_GLOBS = 100
MAX_GLOB_LENGTH = 200
COMMIT_PATTERN = re.compile(r"[0-9a-f]{7,40}")
PATHSPEC_PREFIXES = ("/", ":", "-")


def usable_glob(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    glob = value.strip().replace("\\", "/")
    if not glob or len(glob) > MAX_GLOB_LENGTH:
        return None
    if glob.startswith(PATHSPEC_PREFIXES) or ".." in glob.split("/"):
        return None
    if any(ord(character) < 32 or character == "\x7f" for character in glob):
        return None
    return glob


def globs_of(value: object) -> list[str]:
    candidates: Iterable[object] = (
        [value] if isinstance(value, str) else value if isinstance(value, list) else []
    )
    return [glob for glob in map(usable_glob, candidates) if glob is not None]


def manifest_globs(manifest: Mapping[str, Any] | None) -> list[str]:
    if manifest is None:
        return []
    found: list[str] = []
    for section, key in MANIFEST_GLOB_KEYS.items():
        for entry in mappings_of(manifest.get(section)):
            found.extend(globs_of(entry.get(key)))
    unique = dict.fromkeys(glob for glob in found if glob not in DEFAULT_WATCH_GLOBS)
    return list(unique)[:MAX_MANIFEST_GLOBS]


def recorded_source(manifest: Mapping[str, Any] | None) -> Mapping[str, Any]:
    source = manifest.get("source") if manifest is not None else None
    return source if isinstance(source, Mapping) else {}


def usable_commit(value: object) -> str | None:
    if isinstance(value, str) and COMMIT_PATTERN.fullmatch(value):
        return value
    return None


async def read_bundle_watch(session: AsyncSession, target_id: uuid.UUID) -> BundleWatch:
    await get_target(session, target_id)
    row = await latest_valid_bundle(session, target_id)
    if row is None:
        return BundleWatch(
            target_id=target_id,
            bundle_id=None,
            bundle_version=None,
            source_commit=None,
            source_branch=None,
            source_dirty=None,
            watch_globs=list(DEFAULT_WATCH_GLOBS),
            manifest_globs=[],
        )
    source = recorded_source(row.manifest)
    branch = source.get("branch")
    dirty = source.get("dirty")
    from_manifest = manifest_globs(row.manifest)
    return BundleWatch(
        target_id=target_id,
        bundle_id=row.id,
        bundle_version=row.version,
        source_commit=usable_commit(source.get("commit")) or usable_commit(row.commit_sha),
        source_branch=branch if isinstance(branch, str) else row.branch,
        source_dirty=dirty if isinstance(dirty, bool) else None,
        watch_globs=[*DEFAULT_WATCH_GLOBS, *from_manifest],
        manifest_globs=from_manifest,
    )
