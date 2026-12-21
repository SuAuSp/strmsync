"""Add optional grouping metadata to flat naming rules."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260910_03"
down_revision: str | None = "20260909_02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "naming_rules",
        sa.Column("version_key", sa.String(length=255), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("naming_rules", "version_key")
