"""Add companion_cleanup_suffixes JSON column on tasks."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261223_07"
down_revision: str | None = "20261223_06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column(
            "companion_cleanup_suffixes",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_column("companion_cleanup_suffixes")
