"""Task lifecycle use cases with preview-before-mutation semantics."""

from collections.abc import Callable
from pathlib import Path

from strmsync.application.exceptions import (
    ConfirmationRequiredError,
    TaskAlreadyExistsError,
    TaskNotFoundError,
    TaskPreparationError,
    UnsafeTaskUpdateError,
)
from strmsync.application.models import StoredTask, TaskDraft, TaskPreparation
from strmsync.application.ports import (
    DirectoryServicePort,
    ScannerPort,
    UnitOfWorkFactory,
)
from strmsync.application.target_checks import (
    ExistingTargetState,
    existing_target_warning,
    find_existing_companion_deletions,
    inspect_create_targets,
    normalize_companion_suffixes,
)
from strmsync.domain import PreviousState, build_plan
from strmsync.domain.validation import validate_task
from strmsync.infrastructure.filesystem import PathStatus


class TaskService:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        directory_service: DirectoryServicePort | None = None,
        scanner: ScannerPort | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._directories = directory_service
        self._scanner = scanner

    def prepare_create(self, draft: TaskDraft) -> TaskPreparation:
        validate_task(draft.config)
        normalized_suffixes = normalize_companion_suffixes(draft.companion_cleanup_suffixes)
        draft = TaskDraft(
            config=draft.config,
            create_destination_if_missing=draft.create_destination_if_missing,
            overwrite_existing=draft.overwrite_existing,
            companion_cleanup_suffixes=normalized_suffixes,
        )
        with self._unit_of_work_factory() as unit_of_work:
            duplicate = unit_of_work.tasks.get_by_key(draft.config.task_key)
        preparation = self._prepare(draft, PreviousState())
        if duplicate is None:
            return preparation
        return TaskPreparation(
            draft=preparation.draft,
            source=preparation.source,
            destination=preparation.destination,
            plan=preparation.plan,
            errors=preparation.errors + (f"task key already exists: {draft.config.task_key}",),
            warnings=preparation.warnings,
            create_target_states=preparation.create_target_states,
            companion_deletions=preparation.companion_deletions,
        )

    def create_task(
        self,
        draft: TaskDraft,
        *,
        confirmed: bool = False,
        confirm_destination_creation: bool = False,
        verify_preparation: Callable[[TaskPreparation], None] | None = None,
    ) -> StoredTask:
        if not confirmed:
            raise ConfirmationRequiredError("task creation requires confirmation")
        preparation = self.prepare_create(draft)
        self._require_valid(preparation)
        if verify_preparation is not None:
            verify_preparation(preparation)
        if preparation.destination.status is PathStatus.CREATABLE:
            if not draft.create_destination_if_missing:
                raise ConfirmationRequiredError(
                    "task does not allow creation of the missing destination"
                )
            directories, _ = self._preparation_dependencies()
            directories.create_destination(
                Path(draft.config.destination_root),
                confirmed=confirm_destination_creation,
            )

        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.tasks.get_by_key(draft.config.task_key) is not None:
                raise TaskAlreadyExistsError(
                    f"task key already exists: {draft.config.task_key}"
                )
            stored = unit_of_work.tasks.save(
                draft.config,
                create_destination_if_missing=draft.create_destination_if_missing,
                overwrite_existing=draft.overwrite_existing,
                companion_cleanup_suffixes=preparation.draft.companion_cleanup_suffixes,
            )
            unit_of_work.commit()
            return stored

    def prepare_update(self, task_id: int, draft: TaskDraft) -> TaskPreparation:
        validate_task(draft.config)
        normalized_suffixes = normalize_companion_suffixes(draft.companion_cleanup_suffixes)
        draft = TaskDraft(
            config=draft.config,
            create_destination_if_missing=draft.create_destination_if_missing,
            overwrite_existing=draft.overwrite_existing,
            companion_cleanup_suffixes=normalized_suffixes,
        )
        with self._unit_of_work_factory() as unit_of_work:
            current = unit_of_work.tasks.get(task_id)
            if current is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            duplicate = unit_of_work.tasks.get_by_key(draft.config.task_key)
            previous = unit_of_work.states.get_previous_state(task_id)

        preparation = self._prepare(draft, previous)
        errors = list(preparation.errors)
        if duplicate is not None and duplicate.id != task_id:
            errors.append(f"task key already exists: {draft.config.task_key}")
        if current.config.task_key != draft.config.task_key:
            errors.append("task_key cannot be changed")
        if previous.targets:
            changed = []
            if current.config.source_root != draft.config.source_root:
                changed.append("source_root")
            if current.config.destination_root != draft.config.destination_root:
                changed.append("destination_root")
            if changed:
                errors.append(
                    "cannot change identity or roots after synchronization state exists: "
                    + ", ".join(changed)
                )
        return TaskPreparation(
            draft=draft,
            source=preparation.source,
            destination=preparation.destination,
            plan=preparation.plan,
            errors=tuple(errors),
            warnings=preparation.warnings,
            create_target_states=preparation.create_target_states,
            companion_deletions=preparation.companion_deletions,
        )

    def update_task(
        self,
        task_id: int,
        draft: TaskDraft,
        *,
        confirmed: bool = False,
        confirm_destination_creation: bool = False,
        verify_preparation: Callable[[TaskPreparation], None] | None = None,
    ) -> StoredTask:
        if not confirmed:
            raise ConfirmationRequiredError("task update requires confirmation")
        preparation = self.prepare_update(task_id, draft)
        if any(
            error.startswith(("cannot change identity", "task_key cannot"))
            for error in preparation.errors
        ):
            raise UnsafeTaskUpdateError("; ".join(preparation.errors))
        self._require_valid(preparation)
        if verify_preparation is not None:
            verify_preparation(preparation)
        if preparation.destination.status is PathStatus.CREATABLE:
            if not draft.create_destination_if_missing:
                raise ConfirmationRequiredError(
                    "task does not allow creation of the missing destination"
                )
            directories, _ = self._preparation_dependencies()
            directories.create_destination(
                Path(draft.config.destination_root),
                confirmed=confirm_destination_creation,
            )
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.tasks.get(task_id) is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            stored = unit_of_work.tasks.save(
                draft.config,
                create_destination_if_missing=draft.create_destination_if_missing,
                overwrite_existing=draft.overwrite_existing,
                companion_cleanup_suffixes=preparation.draft.companion_cleanup_suffixes,
            )
            unit_of_work.commit()
            return stored

    def get_task(self, task_id: int) -> StoredTask:
        with self._unit_of_work_factory() as unit_of_work:
            task = unit_of_work.tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"task does not exist: {task_id}")
        return task

    def get_task_by_key(self, task_key: str) -> StoredTask:
        with self._unit_of_work_factory() as unit_of_work:
            task = unit_of_work.tasks.get_by_key(task_key)
        if task is None:
            raise TaskNotFoundError(f"task does not exist: {task_key}")
        return task

    def list_tasks(self) -> tuple[StoredTask, ...]:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.tasks.list()

    def delete_task(self, task_id: int) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            if not unit_of_work.tasks.delete(task_id):
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            unit_of_work.commit()

    def _prepare(self, draft: TaskDraft, previous: PreviousState) -> TaskPreparation:
        directories, scanner = self._preparation_dependencies()
        source = directories.validate_source(Path(draft.config.source_root))
        destination = directories.validate_destination(
            Path(draft.config.destination_root)
        )
        errors: list[str] = []
        warnings: list[str] = []
        if source.status is PathStatus.INVALID:
            errors.append(source.reason or "invalid source directory")
        if destination.status is PathStatus.INVALID:
            errors.append(destination.reason or "invalid destination directory")
        elif destination.status is PathStatus.CREATABLE:
            warnings.append("destination directory needs to be created")
            if not draft.create_destination_if_missing:
                errors.append("missing destination creation is disabled for this task")

        plan = None
        create_target_states: dict[str, ExistingTargetState] = {}
        companion_deletions: tuple[str, ...] = ()
        if not errors:
            current = scanner.scan(source.path)
            plan = build_plan(draft.config, previous, current)
            if plan.conflicts:
                errors.append("synchronization preview contains conflicts")
            if destination.status is PathStatus.EXISTING:
                create_target_states = inspect_create_targets(
                    source.path,
                    destination.path,
                    plan.actions,
                )
                existing_count = sum(
                    1
                    for state in create_target_states.values()
                    if state is ExistingTargetState.DIFFERENT
                )
                warning = existing_target_warning(
                    existing_count,
                    overwrite_existing=draft.overwrite_existing,
                )
                if warning is not None:
                    warnings.append(warning)
                protected = frozenset(
                    target.target_relative_path for target in plan.projected_state.targets
                )
                companion_deletions = find_existing_companion_deletions(
                    destination.path,
                    plan.actions,
                    draft.companion_cleanup_suffixes,
                    protected_targets=protected,
                )
        return TaskPreparation(
            draft=draft,
            source=source,
            destination=destination,
            plan=plan,
            errors=tuple(errors),
            warnings=tuple(warnings),
            create_target_states=create_target_states,
            companion_deletions=companion_deletions,
        )

    @staticmethod
    def _require_valid(preparation: TaskPreparation) -> None:
        if not preparation.valid:
            raise TaskPreparationError("; ".join(preparation.errors))

    def _preparation_dependencies(self) -> tuple[DirectoryServicePort, ScannerPort]:
        if self._directories is None or self._scanner is None:
            raise RuntimeError("task preparation dependencies are not configured")
        return self._directories, self._scanner
