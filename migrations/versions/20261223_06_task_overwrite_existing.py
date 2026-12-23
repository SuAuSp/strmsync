"""Add overwrite_existing flag on tasks for adopting/updating preexisting targets."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261223_06"
down_revision: str | None = "20261221_05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column(
            "overwrite_existing",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_column("overwrite_existing")
