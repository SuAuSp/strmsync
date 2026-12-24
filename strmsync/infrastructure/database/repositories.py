"""Repository adapters between domain models and normalized SQLite rows."""

import json
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from strmsync.application.models import AdminAccount, AIPreferences, ScheduleState
from strmsync.domain import (
    CurrentSnapshot,
    ManagedTarget,
    NamingRule,
    OutputKind,
    PathMapping,
    PlanSummary,
    PreviousState,
    SourceFile,
    SourceVersion,
    TaskConfig,
)
from strmsync.infrastructure.database.models import (
    AdminAccountRow,
    AIPreferencesRow,
    ManagedTargetRow,
    NamingRuleRow,
    PathMappingRow,
    SourceFileRow,
    SourceVersionRow,
    SyncActionLogRow,
    SyncRunRow,
    TaskRow,
    TaskScheduleRow,
)
from strmsync.infrastructure.database.records import (
    StoredActionLog,
    StoredSyncRun,
    StoredTask,
    SyncRunStatus,
)
from strmsync.infrastructure.filesystem import ExecutionResult


def _load_suffixes(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except ValueError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(item for item in parsed if isinstance(item, str) and item)


def _stored_task(row: TaskRow) -> StoredTask:
    return StoredTask(
        id=row.id,
        config=TaskConfig(
            task_key=row.task_key,
            source_root=row.source_root,
            destination_root=row.destination_root,
            rules=tuple(
                NamingRule(
                    rule_key=rule.rule_key,
                    source_pattern=rule.source_pattern,
                    output_kind=OutputKind(rule.output_kind),
                    target_suffix=rule.target_suffix,
                    destination_template=rule.destination_template,
                    episode_offset=rule.episode_offset,
                    priority=rule.priority,
                    version_key=rule.version_key,
                )
                for rule in row.rules
            ),
            path_mappings=tuple(
                PathMapping(
                    source_prefix=mapping.source_prefix,
                    media_prefix=mapping.media_prefix,
                )
                for mapping in row.path_mappings
            ),
            first_episode=row.first_episode,
            last_episode=row.last_episode,
        ),
        create_destination_if_missing=row.create_destination_if_missing,
        created_at=row.created_at,
        updated_at=row.updated_at,
        overwrite_existing=row.overwrite_existing,
        companion_cleanup_suffixes=_load_suffixes(row.companion_cleanup_suffixes),
    )


def _stored_run(row: SyncRunRow) -> StoredSyncRun:
    return StoredSyncRun(
        id=row.id,
        task_id=row.task_id,
        status=SyncRunStatus(row.status),
        dry_run=row.dry_run,
        started_at=row.started_at,
        finished_at=row.finished_at,
        summary=PlanSummary(
            create_count=row.create_count,
            update_count=row.update_count,
            fallback_count=row.fallback_count,
            delete_count=row.delete_count,
            history_removal_count=row.history_removal_count,
            ignored_count=row.ignored_count,
            conflict_count=row.conflict_count,
        ),
        actions=tuple(
            StoredActionLog(
                position=action.position,
                action_type=action.action_type,
                target_relative_path=action.target_relative_path,
                status=action.status,
                message=action.message,
            )
            for action in row.action_logs
        ),
        error=row.error,
    )


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def save(
        self,
        task: TaskConfig,
        *,
        create_destination_if_missing: bool = False,
        overwrite_existing: bool = False,
        companion_cleanup_suffixes: tuple[str, ...] = (),
    ) -> StoredTask:
        row = self._session.scalar(select(TaskRow).where(TaskRow.task_key == task.task_key))
        if row is None:
            row = TaskRow(task_key=task.task_key)
            self._session.add(row)
        else:
            row.rules.clear()
            row.path_mappings.clear()
            self._session.flush()

        row.source_root = task.source_root
        row.destination_root = task.destination_root
        row.first_episode = task.first_episode
        row.last_episode = task.last_episode
        row.create_destination_if_missing = create_destination_if_missing
        row.overwrite_existing = overwrite_existing
        row.companion_cleanup_suffixes = json.dumps(list(companion_cleanup_suffixes))
        row.updated_at = datetime.now(UTC)
        row.rules.extend(
            NamingRuleRow(
                position=position,
                rule_key=rule.rule_key,
                source_pattern=rule.source_pattern,
                output_kind=rule.output_kind.value,
                target_suffix=rule.target_suffix,
                destination_template=rule.destination_template,
                episode_offset=rule.episode_offset,
                priority=rule.priority,
                version_key=rule.version_key,
            )
            for position, rule in enumerate(task.rules)
        )
        row.path_mappings.extend(
            PathMappingRow(
                position=position,
                source_prefix=mapping.source_prefix,
                media_prefix=mapping.media_prefix,
            )
            for position, mapping in enumerate(task.path_mappings)
        )
        self._session.flush()
        return _stored_task(row)

    def get(self, task_id: int) -> StoredTask | None:
        statement = select(TaskRow).where(TaskRow.id == task_id).options(
            selectinload(TaskRow.rules), selectinload(TaskRow.path_mappings)
        )
        row = self._session.scalar(statement)
        return _stored_task(row) if row is not None else None

    def get_by_key(self, task_key: str) -> StoredTask | None:
        statement = select(TaskRow).where(TaskRow.task_key == task_key).options(
            selectinload(TaskRow.rules), selectinload(TaskRow.path_mappings)
        )
        row = self._session.scalar(statement)
        return _stored_task(row) if row is not None else None

    def list(self) -> tuple[StoredTask, ...]:
        statement = select(TaskRow).order_by(TaskRow.task_key).options(
            selectinload(TaskRow.rules), selectinload(TaskRow.path_mappings)
        )
        return tuple(_stored_task(row) for row in self._session.scalars(statement))

    def delete(self, task_id: int) -> bool:
        row = self._session.get(TaskRow, task_id)
        if row is None:
            return False
        self._session.delete(row)
        self._session.flush()
        return True


class StateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_previous_state(self, task_id: int) -> PreviousState:
        statement = (
            select(ManagedTargetRow)
            .where(ManagedTargetRow.task_id == task_id)
            .order_by(ManagedTargetRow.target_relative_path)
            .options(selectinload(ManagedTargetRow.versions))
        )
        return PreviousState(
            tuple(
                ManagedTarget(
                    target_relative_path=row.target_relative_path,
                    episode=row.episode,
                    rule_key=row.rule_key,
                    output_kind=OutputKind(row.output_kind),
                    versions=tuple(
                        SourceVersion(
                            source_relative_path=version.source_relative_path,
                            fingerprint=version.fingerprint,
                        )
                        for version in row.versions
                    ),
                    active_source=row.active_source,
                    rendered_content=row.rendered_content,
                )
                for row in self._session.scalars(statement)
            )
        )

    def get_current_snapshot(self, task_id: int) -> CurrentSnapshot:
        statement = (
            select(SourceFileRow)
            .where(SourceFileRow.task_id == task_id)
            .order_by(SourceFileRow.relative_path)
        )
        return CurrentSnapshot(
            tuple(
                SourceFile(
                    relative_path=row.relative_path,
                    size=row.size,
                    modified_ns=row.modified_ns,
                    fingerprint=row.fingerprint,
                )
                for row in self._session.scalars(statement)
            )
        )

    def replace_state(
        self,
        task_id: int,
        current: CurrentSnapshot,
        projected: PreviousState,
    ) -> None:
        self._session.execute(delete(SourceFileRow).where(SourceFileRow.task_id == task_id))
        self._session.execute(
            delete(ManagedTargetRow).where(ManagedTargetRow.task_id == task_id)
        )
        self._session.flush()

        self._session.add_all(
            SourceFileRow(
                task_id=task_id,
                relative_path=source.relative_path,
                size=source.size,
                modified_ns=source.modified_ns,
                fingerprint=source.fingerprint,
            )
            for source in current.files
        )
        for target in projected.targets:
            row = ManagedTargetRow(
                task_id=task_id,
                target_relative_path=target.target_relative_path,
                episode=target.episode,
                rule_key=target.rule_key,
                output_kind=target.output_kind.value,
                active_source=target.active_source,
                rendered_content=target.rendered_content,
            )
            row.versions.extend(
                SourceVersionRow(
                    position=position,
                    source_relative_path=version.source_relative_path,
                    fingerprint=version.fingerprint,
                )
                for position, version in enumerate(target.versions)
            )
            self._session.add(row)
        self._session.flush()


class SyncRunRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def start(self, task_id: int, *, dry_run: bool, summary: PlanSummary) -> int:
        row = SyncRunRow(
            task_id=task_id,
            status=SyncRunStatus.RUNNING.value,
            dry_run=dry_run,
            create_count=summary.create_count,
            update_count=summary.update_count,
            fallback_count=summary.fallback_count,
            delete_count=summary.delete_count,
            history_removal_count=summary.history_removal_count,
            ignored_count=summary.ignored_count,
            conflict_count=summary.conflict_count,
        )
        self._session.add(row)
        self._session.flush()
        return row.id

    def finish(
        self,
        run_id: int,
        status: SyncRunStatus,
        *,
        execution: ExecutionResult | None = None,
        error: str | None = None,
    ) -> None:
        row = self._session.get(SyncRunRow, run_id)
        if row is None:
            raise LookupError(f"sync run {run_id} does not exist")
        row.status = status.value
        row.finished_at = datetime.now(UTC)
        row.error = error
        if execution is not None:
            row.action_logs.extend(
                SyncActionLogRow(
                    position=position,
                    action_type=type(item.action).__name__,
                    target_relative_path=item.action.target_relative_path,
                    status=item.status.value,
                    message=item.message,
                )
                for position, item in enumerate(execution.results)
            )
        self._session.flush()

    def get(self, run_id: int) -> StoredSyncRun | None:
        statement = (
            select(SyncRunRow)
            .where(SyncRunRow.id == run_id)
            .options(selectinload(SyncRunRow.action_logs))
        )
        row = self._session.scalar(statement)
        if row is None:
            return None
        return _stored_run(row)

    def list_for_task(self, task_id: int, *, limit: int = 50) -> tuple[StoredSyncRun, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        statement = (
            select(SyncRunRow)
            .where(SyncRunRow.task_id == task_id)
            .order_by(SyncRunRow.id.desc())
            .limit(limit)
            .options(selectinload(SyncRunRow.action_logs))
        )
        return tuple(_stored_run(row) for row in self._session.scalars(statement))


class ScheduleRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    @staticmethod
    def _state(row: TaskScheduleRow) -> ScheduleState:
        next_run_at = row.next_run_at
        if next_run_at is not None and next_run_at.tzinfo is None:
            next_run_at = next_run_at.replace(tzinfo=UTC)
        updated_at = row.updated_at
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        return ScheduleState(
            task_id=row.task_id,
            enabled=row.enabled,
            interval_seconds=row.interval_seconds,
            next_run_at=next_run_at,
            updated_at=updated_at,
        )

    def get(self, task_id: int) -> ScheduleState | None:
        row = self._session.get(TaskScheduleRow, task_id)
        return self._state(row) if row is not None else None

    def save(
        self,
        task_id: int,
        *,
        enabled: bool,
        interval_seconds: int,
        next_run_at: datetime | None,
    ) -> ScheduleState:
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be positive")
        row = self._session.get(TaskScheduleRow, task_id)
        if row is None:
            row = TaskScheduleRow(task_id=task_id)
            self._session.add(row)
        row.enabled = enabled
        row.interval_seconds = interval_seconds
        row.next_run_at = next_run_at
        row.updated_at = datetime.now(UTC)
        self._session.flush()
        return self._state(row)

    def list_enabled(self) -> tuple[ScheduleState, ...]:
        statement = (
            select(TaskScheduleRow)
            .where(TaskScheduleRow.enabled.is_(True))
            .order_by(TaskScheduleRow.task_id)
        )
        return tuple(self._state(row) for row in self._session.scalars(statement))


class AdminAccountRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    @staticmethod
    def _to_model(row: AdminAccountRow) -> AdminAccount:
        created_at = (
            row.created_at.replace(tzinfo=UTC)
            if row.created_at.tzinfo is None
            else row.created_at
        )
        updated_at = (
            row.updated_at.replace(tzinfo=UTC)
            if row.updated_at.tzinfo is None
            else row.updated_at
        )
        return AdminAccount(
            username=row.username,
            password_hash=row.password_hash,
            session_secret=row.session_secret,
            must_change_password=row.must_change_password,
            created_at=created_at,
            updated_at=updated_at,
        )

    def get(self) -> AdminAccount | None:
        row = self._session.get(AdminAccountRow, 1)
        return self._to_model(row) if row is not None else None

    def save(
        self,
        *,
        username: str,
        password_hash: str,
        session_secret: str,
        must_change_password: bool,
    ) -> AdminAccount:
        row = self._session.get(AdminAccountRow, 1)
        now = datetime.now(UTC)
        if row is None:
            row = AdminAccountRow(
                id=1,
                username=username,
                password_hash=password_hash,
                session_secret=session_secret,
                must_change_password=must_change_password,
                created_at=now,
                updated_at=now,
            )
            self._session.add(row)
        else:
            row.username = username
            row.password_hash = password_hash
            row.session_secret = session_secret
            row.must_change_password = must_change_password
            row.updated_at = now
        self._session.flush()
        return self._to_model(row)


class AIPreferencesRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    @staticmethod
    def _to_model(row: AIPreferencesRow) -> AIPreferences:
        updated_at = (
            row.updated_at.replace(tzinfo=UTC)
            if row.updated_at.tzinfo is None
            else row.updated_at
        )
        return AIPreferences(
            naming_preferences=row.naming_preferences,
            updated_at=updated_at,
        )

    def get(self) -> AIPreferences | None:
        row = self._session.get(AIPreferencesRow, 1)
        return self._to_model(row) if row is not None else None

    def save(self, naming_preferences: str) -> AIPreferences:
        row = self._session.get(AIPreferencesRow, 1)
        now = datetime.now(UTC)
        if row is None:
            row = AIPreferencesRow(
                id=1,
                naming_preferences=naming_preferences,
                updated_at=now,
            )
            self._session.add(row)
        else:
            row.naming_preferences = naming_preferences
            row.updated_at = now
        self._session.flush()
        return self._to_model(row)
