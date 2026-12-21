"""Add singleton admin_accounts table for first-run password bootstrap."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261221_05"
down_revision: str | None = "20261221_04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("session_secret", sa.String(length=128), nullable=False),
        sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_admin_accounts_singleton"),
    )


def downgrade() -> None:
    op.drop_table("admin_accounts")
