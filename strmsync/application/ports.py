"""Structural interfaces consumed by application services."""

from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self

from strmsync.application.models import (
    AdminAccount,
    AIPreferences,
    ScheduleState,
    StoredSyncRun,
    StoredTask,
    SyncRunStatus,
)
from strmsync.domain import (
    CurrentSnapshot,
    PlanSummary,
    PreviousState,
    SyncAction,
    TaskConfig,
)
from strmsync.infrastructure.filesystem import (
    DirectoryCreationResult,
    ExecutionResult,
    PathValidation,
)


class TaskRepositoryPort(Protocol):
    def save(
        self,
        task: TaskConfig,
        *,
        create_destination_if_missing: bool = False,
        overwrite_existing: bool = False,
        companion_cleanup_suffixes: tuple[str, ...] = (),
    ) -> StoredTask: ...

    def get(self, task_id: int) -> StoredTask | None: ...

    def get_by_key(self, task_key: str) -> StoredTask | None: ...

    def list(self) -> tuple[StoredTask, ...]: ...

    def delete(self, task_id: int) -> bool: ...


class StateRepositoryPort(Protocol):
    def get_previous_state(self, task_id: int) -> PreviousState: ...

    def get_current_snapshot(self, task_id: int) -> CurrentSnapshot: ...

    def replace_state(
        self, task_id: int, current: CurrentSnapshot, projected: PreviousState
    ) -> None: ...


class SyncRunRepositoryPort(Protocol):
    def start(self, task_id: int, *, dry_run: bool, summary: PlanSummary) -> int: ...

    def finish(
        self,
        run_id: int,
        status: SyncRunStatus,
        *,
        execution: ExecutionResult | None = None,
        error: str | None = None,
    ) -> None: ...

    def get(self, run_id: int) -> StoredSyncRun | None: ...

    def list_for_task(
        self, task_id: int, *, limit: int = 50
    ) -> tuple[StoredSyncRun, ...]: ...


class ScheduleRepositoryPort(Protocol):
    def get(self, task_id: int) -> ScheduleState | None: ...

    def save(
        self,
        task_id: int,
        *,
        enabled: bool,
        interval_seconds: int,
        next_run_at: datetime | None,
    ) -> ScheduleState: ...

    def list_enabled(self) -> tuple[ScheduleState, ...]: ...


class AdminAccountRepositoryPort(Protocol):
    def get(self) -> AdminAccount | None: ...

    def save(
        self,
        *,
        username: str,
        password_hash: str,
        session_secret: str,
        must_change_password: bool,
    ) -> AdminAccount: ...


class AIPreferencesRepositoryPort(Protocol):
    def get(self) -> AIPreferences | None: ...

    def save(self, naming_preferences: str) -> AIPreferences: ...


class ScannerPort(Protocol):
    def scan(self, source_dir: Path) -> CurrentSnapshot: ...


class ExecutorPort(Protocol):
    def execute(
        self,
        task: TaskConfig,
        actions: tuple[SyncAction, ...],
        *,
        dry_run: bool = True,
        create_destination: bool = False,
        overwrite_existing: bool = False,
        companion_cleanup_suffixes: tuple[str, ...] = (),
        protected_targets: frozenset[str] = frozenset(),
        allow_missing_source: bool = False,
    ) -> ExecutionResult: ...


class DirectoryServicePort(Protocol):
    def validate_source(self, path: Path) -> PathValidation: ...

    def validate_destination(self, path: Path) -> PathValidation: ...

    def create_destination(
        self, path: Path, *, confirmed: bool
    ) -> DirectoryCreationResult: ...


class UnitOfWork(Protocol):
    @property
    def tasks(self) -> TaskRepositoryPort: ...

    @property
    def states(self) -> StateRepositoryPort: ...

    @property
    def runs(self) -> SyncRunRepositoryPort: ...

    @property
    def schedules(self) -> ScheduleRepositoryPort: ...

    @property
    def admin_accounts(self) -> AdminAccountRepositoryPort: ...

    @property
    def ai_preferences(self) -> AIPreferencesRepositoryPort: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> UnitOfWork: ...
