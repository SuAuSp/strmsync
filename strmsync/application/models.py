"""Input and output records for application use cases."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from strmsync.application.target_checks import ExistingTargetState
from strmsync.domain import CurrentSnapshot, ManagedTarget, PlanSummary, SyncPlan, TaskConfig
from strmsync.infrastructure.filesystem import ExecutionResult, PathValidation


class SyncRunStatus(StrEnum):
    RUNNING = "running"
    DRY_RUN = "dry_run"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class TaskDraft:
    config: TaskConfig
    create_destination_if_missing: bool = False
    overwrite_existing: bool = False
    companion_cleanup_suffixes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StoredTask:
    id: int
    config: TaskConfig
    create_destination_if_missing: bool
    created_at: datetime
    updated_at: datetime
    overwrite_existing: bool = False
    companion_cleanup_suffixes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StoredActionLog:
    position: int
    action_type: str
    target_relative_path: str
    status: str
    message: str


@dataclass(frozen=True, slots=True)
class StoredSyncRun:
    id: int
    task_id: int
    status: SyncRunStatus
    dry_run: bool
    started_at: datetime
    finished_at: datetime | None
    summary: PlanSummary
    actions: tuple[StoredActionLog, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class ScheduleState:
    task_id: int
    enabled: bool
    interval_seconds: int
    next_run_at: datetime | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class TaskPreparation:
    draft: TaskDraft
    source: PathValidation
    destination: PathValidation
    plan: SyncPlan | None
    errors: tuple[str, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    create_target_states: Mapping[str, ExistingTargetState] = field(default_factory=dict)
    companion_deletions: tuple[str, ...] = field(default_factory=tuple)

    @property
    def valid(self) -> bool:
        return not self.errors and self.plan is not None


@dataclass(frozen=True, slots=True)
class SyncPreview:
    task: StoredTask
    current: CurrentSnapshot
    plan: SyncPlan
    warnings: tuple[str, ...] = field(default_factory=tuple)
    create_target_states: Mapping[str, ExistingTargetState] = field(default_factory=dict)
    companion_deletions: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    task: StoredTask
    run_id: int
    plan: SyncPlan
    execution: ExecutionResult
    status: SyncRunStatus

    @property
    def succeeded(self) -> bool:
        return self.status is SyncRunStatus.SUCCEEDED


@dataclass(frozen=True, slots=True)
class TaskOverview:
    task: StoredTask
    schedule: ScheduleState | None
    latest_run: StoredSyncRun | None
    managed_target_count: int
    managed_targets: tuple[ManagedTarget, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class AdminAccount:
    username: str
    password_hash: str
    session_secret: str
    must_change_password: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class BootstrapAdminResult:
    account: AdminAccount
    generated_password: str | None = None


@dataclass(frozen=True, slots=True)
class AIPreferences:
    naming_preferences: str
    updated_at: datetime
