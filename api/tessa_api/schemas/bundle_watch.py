from uuid import UUID

from pydantic import BaseModel, Field


class BundleWatch(BaseModel):
    target_id: UUID
    bundle_id: UUID | None = Field(
        description="latest valid bundle of the target; null when the target has none"
    )
    bundle_version: int | None = Field(description="version of that bundle")
    source_commit: str | None = Field(
        description="commit the bundle describes, from its manifest source section or, "
        "failing that, the commit stored with the bundle; null when it records none"
    )
    source_branch: str | None = Field(description="branch recorded with that commit")
    source_dirty: bool | None = Field(
        description="true when the working tree had uncommitted changes when the bundle was "
        "written, so the commit only approximates the code; null when the manifest has no "
        "source section"
    )
    watch_globs: list[str] = Field(
        description="repository path patterns, in git glob syntax (use them as :(glob) "
        "pathspecs), whose change should trigger a refresh of the manifest: the defaults first, "
        "then the patterns the manifest names"
    )
    manifest_globs: list[str] = Field(
        description="the part of watch_globs that came from the manifest (the code globs of its "
        "features and the source hints of its interfaces)"
    )
