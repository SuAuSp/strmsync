"""Add singleton ai_preferences table for persisted user naming preferences."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261224_08"
down_revision: str | None = "20261223_07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_preferences",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("naming_preferences", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_ai_preferences_singleton"),
    )


def downgrade() -> None:
    op.drop_table("ai_preferences")
