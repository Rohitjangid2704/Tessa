from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FALSE = sa.text("false")


def upgrade() -> None:
    op.add_column(
        "scenarios",
        sa.Column("broken_requirement", sa.Boolean(), server_default=FALSE, nullable=False),
    )


def downgrade() -> None:
    op.drop_column("scenarios", "broken_requirement")
