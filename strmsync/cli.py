"""Command-line presentation adapter for synchronization use cases."""

import argparse
import getpass
import sys
from pathlib import Path

from alembic.util.exc import CommandError
from sqlalchemy.exc import SQLAlchemyError

from strmsync.application import SyncRunStatus, TaskDraft, TaskService
from strmsync.application.exceptions import ApplicationError, TaskNotFoundError
from strmsync.bootstrap import create_runtime
from strmsync.domain import (
    CreateTarget,
    CurrentSnapshot,
    DeleteTarget,
    FallbackTarget,
    IgnoredSource,
    PlanConflict,
    PreviousState,
    RemoveHistoricalVersion,
    SyncAction,
    UpdateTarget,
    build_plan,
)
from strmsync.domain.exceptions import ConfigurationError
from strmsync.infrastructure.config import (
    AppSettings,
    ConfigurationFileError,
    LoadedTask,
    load_settings_file,
    load_task_file,
)
from strmsync.infrastructure.database import (
    SqlAlchemyUnitOfWorkFactory,
    StateRepository,
    SyncRunRepository,
    TaskRepository,
    create_session_factory,
    create_sqlite_engine,
    downgrade_database,
    session_scope,
    upgrade_database,
)
from strmsync.infrastructure.database.engine import SessionFactory
from strmsync.infrastructure.filesystem import (
    ExecutionResult,
    FileSystemExecutor,
    FileSystemScanner,
    PathPolicy,
)
from strmsync.infrastructure.filesystem.exceptions import FileSystemAdapterError
from strmsync.infrastructure.security import hash_password
from strmsync.infrastructure.state_file import StateFileError, load_state_file, save_state_file


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="strmsync")
    subparsers = parser.add_subparsers(dest="command", required=True)
    scan = subparsers.add_parser("scan", help="preview or execute one synchronization scan")
    scan.add_argument("task_file", type=Path)
    scan.add_argument("--apply", action="store_true", help="apply planned file changes")
    scan.add_argument(
        "--create-destination",
        action="store_true",
        help="allow creation when the task also enables it",
    )
    scan.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="allow replacing preexisting destination files with different content",
    )
    state_backend = scan.add_mutually_exclusive_group()
    state_backend.add_argument(
        "--state",
        type=Path,
        help="optional stage-2 JSON state file; SQLite replaces this in stage 3",
    )
    state_backend.add_argument(
        "--database",
        type=Path,
        help="SQLite database for persistent task state and run logs",
    )

    database = subparsers.add_parser("db", help="manage the SQLite schema")
    database_commands = database.add_subparsers(dest="database_command", required=True)
    upgrade = database_commands.add_parser("upgrade", help="upgrade to the latest schema")
    upgrade.add_argument("database", type=Path)
    downgrade = database_commands.add_parser("downgrade", help="remove all managed tables")
    downgrade.add_argument("database", type=Path)

    task = subparsers.add_parser("task", help="manage persisted task configurations")
    task_commands = task.add_subparsers(dest="task_command", required=True)
    import_task = task_commands.add_parser("import", help="import or update a YAML task")
    import_task.add_argument("task_file", type=Path)
    import_task.add_argument("--database", type=Path, required=True)
    import_task.add_argument("--create-destination", action="store_true")
    list_tasks = task_commands.add_parser("list", help="list persisted tasks")
    list_tasks.add_argument("--database", type=Path, required=True)
    show_task = task_commands.add_parser("show", help="show one persisted task")
    show_task.add_argument("task_key")
    show_task.add_argument("--database", type=Path, required=True)
    delete_task = task_commands.add_parser("delete", help="delete only the task database record")
    delete_task.add_argument("task_key")
    delete_task.add_argument("--database", type=Path, required=True)

    sync = subparsers.add_parser("sync", help="run persisted tasks through application services")
    sync_commands = sync.add_subparsers(dest="sync_command", required=True)
    for command_name in ("preview", "run", "reconcile", "history"):
        command = sync_commands.add_parser(command_name)
        command.add_argument("task_key")
        command.add_argument("--settings", type=Path, required=True)

    auth = subparsers.add_parser("auth", help="manage optional dashboard authentication")
    auth_commands = auth.add_subparsers(dest="auth_command", required=True)
    hash_cmd = auth_commands.add_parser(
        "hash-password", help="generate a scrypt password_hash for settings.yaml"
    )
    hash_cmd.add_argument(
        "--stdin",
        action="store_true",
        help="read password from standard input instead of prompting interactively",
    )
    reset_cmd = auth_commands.add_parser(
        "reset-password",
        help="reset the database-managed admin password (interactive, --stdin, or --random)",
    )
    reset_cmd.add_argument("--settings", type=Path, required=True)
    reset_cmd.add_argument("--username", type=str, default=None)
    reset_mode = reset_cmd.add_mutually_exclusive_group()
    reset_mode.add_argument("--random", action="store_true", help="generate a temporary password")
    reset_mode.add_argument("--stdin", action="store_true", help="read new password from stdin")
    return parser


def _action_label(action: SyncAction) -> str:
    if isinstance(action, CreateTarget):
        return "CREATE"
    if isinstance(action, UpdateTarget):
        return "UPDATE"
    if isinstance(action, FallbackTarget):
        return "FALLBACK"
    if isinstance(action, DeleteTarget):
        return "DELETE"
    if isinstance(action, RemoveHistoricalVersion):
        return "HISTORY"
    raise AssertionError(f"unknown action: {action!r}")


def _print_plan(
    plan_actions: tuple[SyncAction, ...],
    ignored: tuple[IgnoredSource, ...],
    conflicts: tuple[PlanConflict, ...],
) -> None:
    for action in plan_actions:
        print(f"{_action_label(action):<9} {action.target_relative_path}")
    for item in ignored:
        print(f"{'IGNORE':<9} {item.relative_path} ({item.reason.value})")
    for conflict in conflicts:
        print(f"{'CONFLICT':<9} {conflict.target_relative_path} ({conflict.reason.value})")


def _load_database_state(
    factory: SessionFactory, loaded: LoadedTask
) -> tuple[int, PreviousState]:
    with session_scope(factory) as session:
        stored = TaskRepository(session).save(
            loaded.task,
            create_destination_if_missing=loaded.create_destination_if_missing,
            overwrite_existing=loaded.overwrite_existing,
            companion_cleanup_suffixes=loaded.companion_cleanup_suffixes,
        )
        return stored.id, StateRepository(session).get_previous_state(stored.id)


def _finish_database_run(
    factory: SessionFactory,
    task_id: int,
    run_id: int,
    *,
    current: CurrentSnapshot,
    projected: PreviousState,
    result: ExecutionResult,
    apply: bool,
    has_conflicts: bool,
) -> None:
    if not result.succeeded:
        status = SyncRunStatus.FAILED
    elif has_conflicts:
        status = SyncRunStatus.CONFLICT
    elif apply:
        status = SyncRunStatus.SUCCEEDED
    else:
        status = SyncRunStatus.DRY_RUN

    errors = "; ".join(item.message for item in result.results if not item.succeeded)
    with session_scope(factory) as session:
        if apply and result.succeeded:
            StateRepository(session).replace_state(task_id, current, projected)
        SyncRunRepository(session).finish(
            run_id,
            status,
            execution=result,
            error=errors or None,
        )


def _fail_database_run(factory: SessionFactory, run_id: int, error: Exception) -> None:
    with session_scope(factory) as session:
        SyncRunRepository(session).finish(
            run_id,
            SyncRunStatus.FAILED,
            error=str(error),
        )


def _run_scan(args: argparse.Namespace) -> int:
    loaded = load_task_file(args.task_file)
    policy = PathPolicy(loaded.allowed_roots)
    scanner = FileSystemScanner(policy)
    executor = FileSystemExecutor(policy)
    database_engine = None
    database_factory: SessionFactory | None = None
    database_task_id: int | None = None
    if args.database is not None:
        upgrade_database(args.database)
        database_engine = create_sqlite_engine(args.database)
        database_factory = create_session_factory(database_engine)
        database_task_id, previous = _load_database_state(database_factory, loaded)
    else:
        previous = load_state_file(args.state) if args.state is not None else PreviousState()

    try:
        current = scanner.scan(Path(loaded.task.source_root))
        plan = build_plan(loaded.task, previous, current)
        _print_plan(plan.actions, plan.ignored, plan.conflicts)
        print(
            "summary: "
            f"create={plan.summary.create_count} "
            f"update={plan.summary.update_count} "
            f"fallback={plan.summary.fallback_count} "
            f"delete={plan.summary.delete_count} "
            f"conflict={plan.summary.conflict_count}"
        )

        run_id: int | None = None
        if database_factory is not None and database_task_id is not None:
            with session_scope(database_factory) as session:
                run_id = SyncRunRepository(session).start(
                    database_task_id,
                    dry_run=not args.apply,
                    summary=plan.summary,
                )

        create_destination = bool(
            args.create_destination and loaded.create_destination_if_missing
        )
        overwrite_existing = bool(args.overwrite_existing or loaded.overwrite_existing)
        protected = frozenset(
            target.target_relative_path for target in plan.projected_state.targets
        )
        try:
            result = executor.execute(
                loaded.task,
                plan.actions,
                dry_run=not args.apply,
                create_destination=create_destination,
                overwrite_existing=overwrite_existing,
                companion_cleanup_suffixes=loaded.companion_cleanup_suffixes,
                protected_targets=protected,
            )
        except FileSystemAdapterError as error:
            if database_factory is not None and run_id is not None:
                _fail_database_run(database_factory, run_id, error)
            raise
        if result.destination_creation is not None:
            if result.destination_creation.would_create:
                print(f"DIRECTORY would create {result.destination_creation.path}")
            elif result.destination_creation.created:
                print(f"DIRECTORY created {result.destination_creation.path}")
        for execution in result.results:
            if not execution.succeeded:
                print(f"ERROR: {execution.message}", file=sys.stderr)

        if (
            database_factory is not None
            and database_task_id is not None
            and run_id is not None
        ):
            _finish_database_run(
                database_factory,
                database_task_id,
                run_id,
                current=current,
                projected=plan.projected_state,
                result=result,
                apply=args.apply,
                has_conflicts=bool(plan.conflicts),
            )

        if not result.succeeded:
            return 1
        if args.apply and args.state is not None:
            save_state_file(args.state, plan.projected_state)
        if plan.conflicts:
            return 2
        return 0
    finally:
        if database_engine is not None:
            database_engine.dispose()


def _run_database_command(args: argparse.Namespace) -> int:
    if args.database_command == "upgrade":
        upgrade_database(args.database)
        print(f"database upgraded: {args.database}")
        return 0
    if args.database_command == "downgrade":
        downgrade_database(args.database)
        print(f"database downgraded: {args.database}")
        return 0
    raise AssertionError(f"unsupported database command: {args.database_command}")


def _run_task_command(args: argparse.Namespace) -> int:
    if args.task_command == "import":
        loaded = load_task_file(args.task_file)
        runtime = create_runtime(AppSettings(args.database, loaded.allowed_roots))
        draft = TaskDraft(
            loaded.task,
            create_destination_if_missing=loaded.create_destination_if_missing,
            overwrite_existing=loaded.overwrite_existing,
            companion_cleanup_suffixes=loaded.companion_cleanup_suffixes,
        )
        try:
            try:
                existing = runtime.tasks.get_task_by_key(loaded.task.task_key)
            except TaskNotFoundError:
                stored = runtime.tasks.create_task(
                    draft,
                    confirmed=True,
                    confirm_destination_creation=args.create_destination,
                )
            else:
                stored = runtime.tasks.update_task(
                    existing.id,
                    draft,
                    confirmed=True,
                    confirm_destination_creation=args.create_destination,
                )
            print(f"task saved: {stored.config.task_key} (id={stored.id})")
            return 0
        finally:
            runtime.close()

    upgrade_database(args.database)
    engine = create_sqlite_engine(args.database)
    unit_of_work_factory = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    service = TaskService(unit_of_work_factory)
    try:
        if args.task_command == "list":
            for stored in service.list_tasks():
                print(
                    f"{stored.config.task_key}\t{stored.config.source_root}"
                    f"\t{stored.config.destination_root}"
                )
            return 0
        if args.task_command == "show":
            stored = service.get_task_by_key(args.task_key)
            print(f"task_key: {stored.config.task_key}")
            print(f"source_root: {stored.config.source_root}")
            print(f"destination_root: {stored.config.destination_root}")
            print(f"rules: {len(stored.config.rules)}")
            return 0
        if args.task_command == "delete":
            stored = service.get_task_by_key(args.task_key)
            service.delete_task(stored.id)
            print(f"task deleted: {stored.config.task_key}")
            return 0
    finally:
        engine.dispose()
    raise AssertionError(f"unsupported task command: {args.task_command}")


def _run_sync_command(args: argparse.Namespace) -> int:
    settings = load_settings_file(args.settings)
    runtime = create_runtime(settings)
    try:
        task = runtime.tasks.get_task_by_key(args.task_key)
        if args.sync_command == "preview":
            preview = runtime.sync.preview(task.id)
            _print_plan(
                preview.plan.actions,
                preview.plan.ignored,
                preview.plan.conflicts,
            )
            return 2 if preview.plan.conflicts else 0
        if args.sync_command in {"run", "reconcile"}:
            outcome = (
                runtime.sync.reconcile(task.id)
                if args.sync_command == "reconcile"
                else runtime.sync.scan_once(task.id)
            )
            _print_plan(
                outcome.plan.actions,
                outcome.plan.ignored,
                outcome.plan.conflicts,
            )
            print(f"run={outcome.run_id} status={outcome.status.value}")
            if outcome.status is SyncRunStatus.FAILED:
                return 1
            if outcome.status is SyncRunStatus.CONFLICT:
                return 2
            return 0
        if args.sync_command == "history":
            for run in runtime.sync.get_history(task.id):
                print(f"{run.id}\t{run.status.value}\t{run.started_at.isoformat()}")
            return 0
    finally:
        runtime.close()
    raise AssertionError(f"unsupported sync command: {args.sync_command}")


def _run_auth_command(args: argparse.Namespace) -> int:
    if args.auth_command == "hash-password":
        if args.stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("Password: ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                print("error: passwords do not match", file=sys.stderr)
                return 1
        if not password:
            print("error: password must not be empty", file=sys.stderr)
            return 1
        print(hash_password(password))
        return 0
    if args.auth_command == "reset-password":
        settings = load_settings_file(args.settings)
        runtime = create_runtime(settings)
        try:
            new_password: str | None = None
            if args.random:
                new_password = None
            elif args.stdin:
                new_password = sys.stdin.readline().rstrip("\r\n")
            else:
                first = getpass.getpass("New password (at least 8 characters): ")
                second = getpass.getpass("Confirm new password: ")
                if first != second:
                    print("error: passwords do not match", file=sys.stderr)
                    return 1
                new_password = first
            account, password = runtime.auth.reset_password(
                new_password=new_password,
                username=args.username,
            )
            if account.must_change_password:
                print(f"admin password reset for '{account.username}'")
                print(f"temporary password: {password}")
                print("you will be required to change it after signing in.")
            else:
                print(f"admin password updated for '{account.username}'")
            return 0
        finally:
            runtime.close()
    raise AssertionError(f"unsupported auth command: {args.auth_command}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            return _run_scan(args)
        if args.command == "db":
            return _run_database_command(args)
        if args.command == "task":
            return _run_task_command(args)
        if args.command == "sync":
            return _run_sync_command(args)
        if args.command == "auth":
            return _run_auth_command(args)
    except (
        ConfigurationError,
        ConfigurationFileError,
        FileSystemAdapterError,
        StateFileError,
        SQLAlchemyError,
        CommandError,
        ApplicationError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    parser.error(f"unsupported command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
