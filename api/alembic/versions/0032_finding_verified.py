from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("findings", sa.Column("verified_commit", sa.Text(), nullable=True))
    op.add_column("findings", sa.Column("verified_run_id", sa.Uuid(), nullable=True))
    op.add_column("findings", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("findings", sa.Column("verified_url", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("fk_findings_verified_run_id_runs"),
        "findings",
        "runs",
        ["verified_run_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_findings_verified_run_id_runs"), "findings", type_="foreignkey")
    op.drop_column("findings", "verified_url")
    op.drop_column("findings", "verified_at")
    op.drop_column("findings", "verified_run_id")
    op.drop_column("findings", "verified_commit")
