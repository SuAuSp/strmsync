"""Persist last rendered STRM content on managed targets."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261221_04"
down_revision: str | None = "20260910_03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "managed_targets",
        sa.Column("rendered_content", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("managed_targets", "rendered_content")
