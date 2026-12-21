"""Create task, synchronization state, and run log tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260908_01"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_key", sa.String(length=255), nullable=False),
        sa.Column("source_root", sa.Text(), nullable=False),
        sa.Column("destination_root", sa.Text(), nullable=False),
        sa.Column("first_episode", sa.Integer(), nullable=False),
        sa.Column("last_episode", sa.Integer(), nullable=True),
        sa.Column("create_destination_if_missing", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tasks_task_key", "tasks", ["task_key"], unique=True)

    op.create_table(
        "naming_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("rule_key", sa.String(length=255), nullable=False),
        sa.Column("source_pattern", sa.Text(), nullable=False),
        sa.Column("output_kind", sa.String(length=16), nullable=False),
        sa.Column("target_suffix", sa.String(length=255), nullable=False),
        sa.Column("destination_template", sa.Text(), nullable=False),
        sa.Column("episode_offset", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("task_id", "position", name="uq_naming_rules_task_position"),
        sa.UniqueConstraint("task_id", "rule_key", name="uq_naming_rules_task_rule_key"),
    )
    op.create_index("ix_naming_rules_task_id", "naming_rules", ["task_id"])

    op.create_table(
        "path_mappings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source_prefix", sa.Text(), nullable=False),
        sa.Column("media_prefix", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("task_id", "position", name="uq_path_mappings_task_position"),
    )
    op.create_index("ix_path_mappings_task_id", "path_mappings", ["task_id"])

    op.create_table(
        "source_files",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("modified_ns", sa.Integer(), nullable=True),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("task_id", "relative_path", name="uq_source_files_task_path"),
    )
    op.create_index("ix_source_files_task_id", "source_files", ["task_id"])

    op.create_table(
        "managed_targets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("target_relative_path", sa.Text(), nullable=False),
        sa.Column("episode", sa.Integer(), nullable=False),
        sa.Column("rule_key", sa.String(length=255), nullable=False),
        sa.Column("output_kind", sa.String(length=16), nullable=False),
        sa.Column("active_source", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("task_id", "target_relative_path", name="uq_targets_task_path"),
    )
    op.create_index("ix_managed_targets_task_id", "managed_targets", ["task_id"])

    op.create_table(
        "source_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source_relative_path", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["target_id"], ["managed_targets.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("target_id", "position", name="uq_versions_target_position"),
        sa.UniqueConstraint(
            "target_id", "source_relative_path", name="uq_versions_target_source"
        ),
    )
    op.create_index("ix_source_versions_target_id", "source_versions", ["target_id"])

    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("create_count", sa.Integer(), nullable=False),
        sa.Column("update_count", sa.Integer(), nullable=False),
        sa.Column("fallback_count", sa.Integer(), nullable=False),
        sa.Column("delete_count", sa.Integer(), nullable=False),
        sa.Column("history_removal_count", sa.Integer(), nullable=False),
        sa.Column("ignored_count", sa.Integer(), nullable=False),
        sa.Column("conflict_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_sync_runs_task_id", "sync_runs", ["task_id"])

    op.create_table(
        "sync_action_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("target_relative_path", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["sync_runs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "position", name="uq_action_logs_run_position"),
    )
    op.create_index("ix_sync_action_logs_run_id", "sync_action_logs", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_sync_action_logs_run_id", table_name="sync_action_logs")
    op.drop_table("sync_action_logs")
    op.drop_index("ix_sync_runs_task_id", table_name="sync_runs")
    op.drop_table("sync_runs")
    op.drop_index("ix_source_versions_target_id", table_name="source_versions")
    op.drop_table("source_versions")
    op.drop_index("ix_managed_targets_task_id", table_name="managed_targets")
    op.drop_table("managed_targets")
    op.drop_index("ix_source_files_task_id", table_name="source_files")
    op.drop_table("source_files")
    op.drop_index("ix_path_mappings_task_id", table_name="path_mappings")
    op.drop_table("path_mappings")
    op.drop_index("ix_naming_rules_task_id", table_name="naming_rules")
    op.drop_table("naming_rules")
    op.drop_index("ix_tasks_task_key", table_name="tasks")
    op.drop_table("tasks")
