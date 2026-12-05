import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from tessa_api.ids import new_id

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROMPTS_DIRECTORY = Path(__file__).resolve().parents[2] / "prompts"
TEMPLATE_NAME = "propose"
PREVIOUS_VERSION = 2
UNFILLED_PIN = "SHA256_TO_FILL"


@dataclass(frozen=True)
class ShippedTemplate:
    name: str
    version: int
    sha256: str
    variables: tuple[str, ...]

    @property
    def path(self) -> Path:
        return PROMPTS_DIRECTORY / f"{self.name}.v{self.version}.md"


SHIPPED_TEMPLATES = (
    ShippedTemplate(
        name=TEMPLATE_NAME,
        version=3,
        sha256="2cccea47418fb3d7c0b47bf8771bd9fe319e7aa079c03f13e68dfc6293441b81",
        variables=(
            "BUNDLE_VERSION",
            "TARGET_TOKEN",
            "PROMPT_ISSUE_ID",
            "PROPOSAL_SCHEMA_URL",
            "SINCE",
            "FOCUS",
            "AREAS",
            "PREVIOUS",
            "HISTORY",
            "ANSWERS_BLOCK",
            "VOCABULARY",
        ),
    ),
)

prompt_templates = sa.table(
    "prompt_templates",
    sa.column("id", sa.Uuid()),
    sa.column("name", sa.Text()),
    sa.column("version", sa.Integer()),
    sa.column("text", sa.Text()),
    sa.column("variables", postgresql.JSONB(astext_type=sa.Text())),
    sa.column("is_current", sa.Boolean()),
)


def read_shipped_text(template: ShippedTemplate) -> str:
    text = template.path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if template.sha256 == UNFILLED_PIN:
        raise RuntimeError(
            f"The sha256 pin of {template.path.name} is not filled in yet: replace "
            f"{UNFILLED_PIN} in {Path(__file__).name} with {digest}"
        )
    if digest != template.sha256:
        raise RuntimeError(
            f"{template.path.name} changed after it shipped: restore it, or add a new version "
            "of the template together with a migration that flips is_current"
        )
    return text


def set_current(version: int, is_current: bool) -> None:
    op.execute(
        prompt_templates.update()
        .where(
            sa.and_(
                prompt_templates.c.name == TEMPLATE_NAME,
                prompt_templates.c.version == version,
            )
        )
        .values(is_current=is_current)
    )


def upgrade() -> None:
    set_current(PREVIOUS_VERSION, False)
    op.bulk_insert(
        prompt_templates,
        [
            {
                "id": new_id(),
                "name": template.name,
                "version": template.version,
                "text": read_shipped_text(template),
                "variables": list(template.variables),
                "is_current": True,
            }
            for template in SHIPPED_TEMPLATES
        ],
    )


def downgrade() -> None:
    for template in SHIPPED_TEMPLATES:
        op.execute(
            prompt_templates.delete().where(
                sa.and_(
                    prompt_templates.c.name == template.name,
                    prompt_templates.c.version == template.version,
                )
            )
        )
    set_current(PREVIOUS_VERSION, True)
