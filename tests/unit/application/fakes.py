"""In-memory ports for application service tests."""

from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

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
from strmsync.infrastructure.filesystem import ExecutionResult


class FakeStore:
    def __init__(self) -> None:
        self.tasks: dict[int, StoredTask] = {}
        self.states: dict[int, PreviousState] = {}
        self.snapshots: dict[int, CurrentSnapshot] = {}
        self.runs: dict[int, StoredSyncRun] = {}
        self.schedules: dict[int, ScheduleState] = {}
        self.admin_account: AdminAccount | None = None
        self.ai_preferences: AIPreferences | None = None
        self.next_task_id = 1
        self.next_run_id = 1
        self.commit_count = 0


class FakeTaskRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def save(
        self,
        task: TaskConfig,
        *,
        create_destination_if_missing: bool = False,
        overwrite_existing: bool = False,
        companion_cleanup_suffixes: tuple[str, ...] = (),
    ) -> StoredTask:
        existing = self.get_by_key(task.task_key)
        now = datetime.now(UTC)
        task_id = existing.id if existing is not None else self.store.next_task_id
        if existing is None:
            self.store.next_task_id += 1
        stored = StoredTask(
            task_id,
            task,
            create_destination_if_missing,
            existing.created_at if existing is not None else now,
            now,
            overwrite_existing=overwrite_existing,
            companion_cleanup_suffixes=companion_cleanup_suffixes,
        )
        self.store.tasks[task_id] = stored
        return stored

    def get(self, task_id: int) -> StoredTask | None:
        return self.store.tasks.get(task_id)

    def get_by_key(self, task_key: str) -> StoredTask | None:
        return next(
            (task for task in self.store.tasks.values() if task.config.task_key == task_key),
            None,
        )

    def list(self) -> tuple[StoredTask, ...]:
        return tuple(sorted(self.store.tasks.values(), key=lambda task: task.config.task_key))

    def delete(self, task_id: int) -> bool:
        if task_id not in self.store.tasks:
            return False
        del self.store.tasks[task_id]
        self.store.states.pop(task_id, None)
        self.store.snapshots.pop(task_id, None)
        return True


class FakeStateRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def get_previous_state(self, task_id: int) -> PreviousState:
        return self.store.states.get(task_id, PreviousState())

    def get_current_snapshot(self, task_id: int) -> CurrentSnapshot:
        return self.store.snapshots.get(task_id, CurrentSnapshot())

    def replace_state(
        self, task_id: int, current: CurrentSnapshot, projected: PreviousState
    ) -> None:
        self.store.snapshots[task_id] = current
        self.store.states[task_id] = projected


class FakeRunRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def start(self, task_id: int, *, dry_run: bool, summary: PlanSummary) -> int:
        run_id = self.store.next_run_id
        self.store.next_run_id += 1
        self.store.runs[run_id] = StoredSyncRun(
            run_id,
            task_id,
            SyncRunStatus.RUNNING,
            dry_run,
            datetime.now(UTC),
            None,
            summary,
            (),
            None,
        )
        return run_id

    def finish(
        self,
        run_id: int,
        status: SyncRunStatus,
        *,
        execution: ExecutionResult | None = None,
        error: str | None = None,
    ) -> None:
        old = self.store.runs[run_id]
        self.store.runs[run_id] = StoredSyncRun(
            old.id,
            old.task_id,
            status,
            old.dry_run,
            old.started_at,
            datetime.now(UTC),
            old.summary,
            (),
            error,
        )

    def get(self, run_id: int) -> StoredSyncRun | None:
        return self.store.runs.get(run_id)

    def list_for_task(
        self, task_id: int, *, limit: int = 50
    ) -> tuple[StoredSyncRun, ...]:
        matching = [run for run in self.store.runs.values() if run.task_id == task_id]
        return tuple(sorted(matching, key=lambda run: run.id, reverse=True)[:limit])


class FakeScheduleRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def get(self, task_id: int) -> ScheduleState | None:
        return self.store.schedules.get(task_id)

    def save(
        self,
        task_id: int,
        *,
        enabled: bool,
        interval_seconds: int,
        next_run_at: datetime | None,
    ) -> ScheduleState:
        state = ScheduleState(
            task_id,
            enabled,
            interval_seconds,
            next_run_at,
            datetime.now(UTC),
        )
        self.store.schedules[task_id] = state
        return state

    def list_enabled(self) -> tuple[ScheduleState, ...]:
        return tuple(
            schedule
            for _, schedule in sorted(self.store.schedules.items())
            if schedule.enabled
        )


class FakeAdminAccountRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def get(self) -> AdminAccount | None:
        return self.store.admin_account

    def save(
        self,
        *,
        username: str,
        password_hash: str,
        session_secret: str,
        must_change_password: bool,
    ) -> AdminAccount:
        now = datetime.now(UTC)
        created_at = (
            self.store.admin_account.created_at
            if self.store.admin_account is not None
            else now
        )
        account = AdminAccount(
            username=username,
            password_hash=password_hash,
            session_secret=session_secret,
            must_change_password=must_change_password,
            created_at=created_at,
            updated_at=now,
        )
        self.store.admin_account = account
        return account


class FakeAIPreferencesRepository:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def get(self) -> AIPreferences | None:
        return self.store.ai_preferences

    def save(self, naming_preferences: str) -> AIPreferences:
        prefs = AIPreferences(
            naming_preferences=naming_preferences,
            updated_at=datetime.now(UTC),
        )
        self.store.ai_preferences = prefs
        return prefs


class FakeUnitOfWork:
    def __init__(self, store: FakeStore) -> None:
        self.store = store
        self.tasks = FakeTaskRepository(store)
        self.states = FakeStateRepository(store)
        self.runs = FakeRunRepository(store)
        self.schedules = FakeScheduleRepository(store)
        self.admin_accounts = FakeAdminAccountRepository(store)
        self.ai_preferences = FakeAIPreferencesRepository(store)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def commit(self) -> None:
        self.store.commit_count += 1

    def rollback(self) -> None:
        return None


class FakeUnitOfWorkFactory:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def __call__(self) -> FakeUnitOfWork:
        return FakeUnitOfWork(self.store)


class FakeScanner:
    def __init__(self, snapshot: CurrentSnapshot) -> None:
        self.snapshot = snapshot
        self.calls = 0

    def scan(self, source_dir: Path) -> CurrentSnapshot:
        self.calls += 1
        return self.snapshot


class FakeExecutor:
    def __init__(
        self,
        result: ExecutionResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result or ExecutionResult(dry_run=False)
        self.error = error
        self.calls = 0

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
    ) -> ExecutionResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result
