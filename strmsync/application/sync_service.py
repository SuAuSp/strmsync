"""Single-task synchronization orchestration."""

from collections import Counter
from pathlib import Path

from strmsync.application.exceptions import SyncExecutionError, TaskNotFoundError
from strmsync.application.models import (
    StoredSyncRun,
    SyncOutcome,
    SyncPreview,
    SyncRunStatus,
)
from strmsync.application.ports import ExecutorPort, ScannerPort, UnitOfWorkFactory
from strmsync.application.target_checks import (
    ExistingTargetState,
    existing_target_warning,
    find_existing_companion_deletions,
    inspect_create_targets,
)
from strmsync.domain import CurrentSnapshot, PlanSummary, build_plan
from strmsync.infrastructure.filesystem import ExecutionResult


def _summarize_execution_errors(execution: ExecutionResult) -> str:
    counts = Counter(item.message for item in execution.results if not item.succeeded)
    parts = [
        f"{message} (×{count})" if count > 1 else message
        for message, count in counts.items()
    ]
    return "; ".join(parts)


class SyncService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        scanner: ScannerPort,
        executor: ExecutorPort,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._scanner = scanner
        self._executor = executor

    def preview(self, task_id: int) -> SyncPreview:
        with self._unit_of_work_factory() as unit_of_work:
            task = unit_of_work.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            previous = unit_of_work.states.get_previous_state(task_id)
        current = self._scanner.scan(Path(task.config.source_root))
        plan = build_plan(task.config, previous, current)
        create_target_states = inspect_create_targets(
            Path(task.config.source_root),
            Path(task.config.destination_root),
            plan.actions,
        )
        existing_count = sum(
            1
            for state in create_target_states.values()
            if state is ExistingTargetState.DIFFERENT
        )
        warning = existing_target_warning(
            existing_count,
            overwrite_existing=task.overwrite_existing,
        )
        warnings = (warning,) if warning is not None else ()
        protected = frozenset(
            target.target_relative_path for target in plan.projected_state.targets
        )
        companion_deletions = find_existing_companion_deletions(
            Path(task.config.destination_root),
            plan.actions,
            task.companion_cleanup_suffixes,
            protected_targets=protected,
        )
        return SyncPreview(
            task,
            current,
            plan,
            warnings=warnings,
            create_target_states=create_target_states,
            companion_deletions=companion_deletions,
        )

    def preview_cleanup(self, task_id: int) -> SyncPreview:
        with self._unit_of_work_factory() as unit_of_work:
            task = unit_of_work.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            previous = unit_of_work.states.get_previous_state(task_id)
        if Path(task.config.source_root).exists():
            raise ValueError(
                "source directory still exists; run a normal scan instead"
            )
        empty = CurrentSnapshot()
        plan = build_plan(task.config, previous, empty)
        companion_deletions = find_existing_companion_deletions(
            Path(task.config.destination_root),
            plan.actions,
            task.companion_cleanup_suffixes,
            protected_targets=frozenset(),
        )
        return SyncPreview(
            task,
            empty,
            plan,
            warnings=(),
            create_target_states={},
            companion_deletions=companion_deletions,
        )

    def scan_once(self, task_id: int) -> SyncOutcome:
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.tasks.get(task_id) is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
        try:
            preview = self.preview(task_id)
        except Exception as error:
            with self._unit_of_work_factory() as unit_of_work:
                run_id = unit_of_work.runs.start(
                    task_id,
                    dry_run=False,
                    summary=PlanSummary(),
                )
                unit_of_work.commit()
            self._record_failure(run_id, error)
            raise
        with self._unit_of_work_factory() as unit_of_work:
            run_id = unit_of_work.runs.start(
                task_id,
                dry_run=False,
                summary=preview.plan.summary,
            )
            unit_of_work.commit()

        protected = frozenset(
            target.target_relative_path
            for target in preview.plan.projected_state.targets
        )
        try:
            execution = self._executor.execute(
                preview.task.config,
                preview.plan.actions,
                dry_run=False,
                create_destination=preview.task.create_destination_if_missing,
                overwrite_existing=preview.task.overwrite_existing,
                companion_cleanup_suffixes=preview.task.companion_cleanup_suffixes,
                protected_targets=protected,
            )
        except Exception as error:
            self._record_failure(run_id, error)
            raise SyncExecutionError(str(error)) from error

        if not execution.succeeded:
            status = SyncRunStatus.FAILED
            execution_error = _summarize_execution_errors(execution)
        elif preview.plan.conflicts:
            status = SyncRunStatus.CONFLICT
            execution_error = "synchronization plan contains conflicts"
        else:
            status = SyncRunStatus.SUCCEEDED
            execution_error = None

        with self._unit_of_work_factory() as unit_of_work:
            if execution.succeeded:
                unit_of_work.states.replace_state(
                    task_id,
                    preview.current,
                    preview.plan.projected_state,
                )
            unit_of_work.runs.finish(
                run_id,
                status,
                execution=execution,
                error=execution_error,
            )
            unit_of_work.commit()
        return SyncOutcome(preview.task, run_id, preview.plan, execution, status)

    def cleanup_managed_targets(self, task_id: int) -> SyncOutcome:
        preview = self.preview_cleanup(task_id)
        with self._unit_of_work_factory() as unit_of_work:
            run_id = unit_of_work.runs.start(
                task_id,
                dry_run=False,
                summary=preview.plan.summary,
            )
            unit_of_work.commit()

        try:
            execution = self._executor.execute(
                preview.task.config,
                preview.plan.actions,
                dry_run=False,
                create_destination=False,
                overwrite_existing=False,
                companion_cleanup_suffixes=preview.task.companion_cleanup_suffixes,
                protected_targets=frozenset(),
                allow_missing_source=True,
            )
        except Exception as error:
            self._record_failure(run_id, error)
            raise SyncExecutionError(str(error)) from error

        if not execution.succeeded:
            status = SyncRunStatus.FAILED
            execution_error = _summarize_execution_errors(execution)
        else:
            status = SyncRunStatus.SUCCEEDED
            execution_error = None

        with self._unit_of_work_factory() as unit_of_work:
            if execution.succeeded:
                unit_of_work.states.replace_state(
                    task_id,
                    preview.current,
                    preview.plan.projected_state,
                )
            unit_of_work.runs.finish(
                run_id,
                status,
                execution=execution,
                error=execution_error,
            )
            unit_of_work.commit()
        return SyncOutcome(preview.task, run_id, preview.plan, execution, status)

    def reconcile(self, task_id: int) -> SyncOutcome:
        """Idempotently rerun a task after an interrupted or uncertain execution."""
        return self.scan_once(task_id)

    def get_history(self, task_id: int, *, limit: int = 50) -> tuple[StoredSyncRun, ...]:
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.tasks.get(task_id) is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            return unit_of_work.runs.list_for_task(task_id, limit=limit)

    def _record_failure(self, run_id: int, error: Exception) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.runs.finish(
                run_id,
                SyncRunStatus.FAILED,
                error=str(error),
            )
            unit_of_work.commit()
