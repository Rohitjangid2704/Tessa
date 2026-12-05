from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL_DAYS = 30


def upgrade() -> None:
    op.add_column(
        "findings", sa.Column("waiver_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("findings", sa.Column("waiver_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_findings_waiver_by_users"),
        "findings",
        "users",
        ["waiver_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        f"UPDATE findings SET waiver_expires_at = now() + interval '{BACKFILL_DAYS} days' "
        "WHERE status = 'known_gap' AND waiver_expires_at IS NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_findings_waiver_by_users"), "findings", type_="foreignkey")
    op.drop_column("findings", "waiver_by")
    op.drop_column("findings", "waiver_expires_at")
