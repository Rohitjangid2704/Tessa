from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FALSE = sa.text("false")
TRUE = sa.text("true")
ZERO = sa.text("0")


def upgrade() -> None:
    op.add_column(
        "scenarios", sa.Column("in_shadow", sa.Boolean(), server_default=FALSE, nullable=False)
    )
    op.alter_column("scenarios", "in_shadow", server_default=TRUE)
    op.add_column(
        "scenarios", sa.Column("shadow_passes", sa.Integer(), server_default=ZERO, nullable=False)
    )
    op.add_column(
        "targets", sa.Column("in_shadow", sa.Boolean(), server_default=FALSE, nullable=False)
    )
    op.add_column(
        "targets", sa.Column("shadow_passes", sa.Integer(), server_default=ZERO, nullable=False)
    )


def downgrade() -> None:
    op.drop_column("targets", "shadow_passes")
    op.drop_column("targets", "in_shadow")
    op.drop_column("scenarios", "shadow_passes")
    op.drop_column("scenarios", "in_shadow")
