"""SQLAlchemy persistence models for synchronization tasks and state."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TaskRow(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    source_root: Mapped[str] = mapped_column(Text)
    destination_root: Mapped[str] = mapped_column(Text)
    first_episode: Mapped[int] = mapped_column(Integer, default=1)
    last_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    create_destination_if_missing: Mapped[bool] = mapped_column(Boolean, default=False)
    overwrite_existing: Mapped[bool] = mapped_column(Boolean, default=False)
    companion_cleanup_suffixes: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    rules: Mapped[list["NamingRuleRow"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="NamingRuleRow.position",
    )
    path_mappings: Mapped[list["PathMappingRow"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="PathMappingRow.position",
    )


class NamingRuleRow(Base):
    __tablename__ = "naming_rules"
    __table_args__ = (
        UniqueConstraint("task_id", "rule_key", name="uq_naming_rules_task_rule_key"),
        UniqueConstraint("task_id", "position", name="uq_naming_rules_task_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    rule_key: Mapped[str] = mapped_column(String(255))
    source_pattern: Mapped[str] = mapped_column(Text)
    output_kind: Mapped[str] = mapped_column(String(16))
    target_suffix: Mapped[str] = mapped_column(String(255))
    destination_template: Mapped[str] = mapped_column(Text)
    episode_offset: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    version_key: Mapped[str] = mapped_column(String(255), default="")

    task: Mapped[TaskRow] = relationship(back_populates="rules")


class PathMappingRow(Base):
    __tablename__ = "path_mappings"
    __table_args__ = (
        UniqueConstraint("task_id", "position", name="uq_path_mappings_task_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    source_prefix: Mapped[str] = mapped_column(Text)
    media_prefix: Mapped[str] = mapped_column(Text)

    task: Mapped[TaskRow] = relationship(back_populates="path_mappings")


class TaskScheduleRow(Base):
    __tablename__ = "task_schedules"
    __table_args__ = (
        CheckConstraint("interval_seconds > 0", name="ck_schedule_positive_interval"),
    )

    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_seconds: Mapped[int] = mapped_column(Integer)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class SourceFileRow(Base):
    __tablename__ = "source_files"
    __table_args__ = (
        UniqueConstraint("task_id", "relative_path", name="uq_source_files_task_path"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    relative_path: Mapped[str] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    modified_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)


class ManagedTargetRow(Base):
    __tablename__ = "managed_targets"
    __table_args__ = (
        UniqueConstraint("task_id", "target_relative_path", name="uq_targets_task_path"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    target_relative_path: Mapped[str] = mapped_column(Text)
    episode: Mapped[int] = mapped_column(Integer)
    rule_key: Mapped[str] = mapped_column(String(255))
    output_kind: Mapped[str] = mapped_column(String(16))
    active_source: Mapped[str] = mapped_column(Text)
    rendered_content: Mapped[str | None] = mapped_column(Text, nullable=True)

    versions: Mapped[list["SourceVersionRow"]] = relationship(
        back_populates="target",
        cascade="all, delete-orphan",
        order_by="SourceVersionRow.position",
    )


class SourceVersionRow(Base):
    __tablename__ = "source_versions"
    __table_args__ = (
        UniqueConstraint("target_id", "position", name="uq_versions_target_position"),
        UniqueConstraint("target_id", "source_relative_path", name="uq_versions_target_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target_id: Mapped[int] = mapped_column(
        ForeignKey("managed_targets.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    source_relative_path: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)

    target: Mapped[ManagedTargetRow] = relationship(back_populates="versions")


class SyncRunRow(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32))
    dry_run: Mapped[bool] = mapped_column(Boolean)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    create_count: Mapped[int] = mapped_column(Integer, default=0)
    update_count: Mapped[int] = mapped_column(Integer, default=0)
    fallback_count: Mapped[int] = mapped_column(Integer, default=0)
    delete_count: Mapped[int] = mapped_column(Integer, default=0)
    history_removal_count: Mapped[int] = mapped_column(Integer, default=0)
    ignored_count: Mapped[int] = mapped_column(Integer, default=0)
    conflict_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    action_logs: Mapped[list["SyncActionLogRow"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="SyncActionLogRow.position",
    )


class SyncActionLogRow(Base):
    __tablename__ = "sync_action_logs"
    __table_args__ = (
        UniqueConstraint("run_id", "position", name="uq_action_logs_run_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("sync_runs.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    action_type: Mapped[str] = mapped_column(String(64))
    target_relative_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)

    run: Mapped[SyncRunRow] = relationship(back_populates="action_logs")


class AdminAccountRow(Base):
    __tablename__ = "admin_accounts"
    __table_args__ = (CheckConstraint("id = 1", name="ck_admin_accounts_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    username: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(Text)
    session_secret: Mapped[str] = mapped_column(String(128))
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class AIPreferencesRow(Base):
    __tablename__ = "ai_preferences"
    __table_args__ = (CheckConstraint("id = 1", name="ck_ai_preferences_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    naming_preferences: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
