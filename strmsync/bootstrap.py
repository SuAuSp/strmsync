"""Composition root connecting application services to local adapters."""

from dataclasses import dataclass

from sqlalchemy import Engine

from strmsync.application import (
    AuthService,
    DirectoryService,
    RuleService,
    SyncService,
    TaskOverviewService,
    TaskService,
)
from strmsync.infrastructure.config import AppSettings
from strmsync.infrastructure.database import (
    SqlAlchemyUnitOfWorkFactory,
    create_session_factory,
    create_sqlite_engine,
    upgrade_database,
)
from strmsync.infrastructure.filesystem import FileSystemExecutor, FileSystemScanner, PathPolicy
from strmsync.scheduler import TaskManager, ThreadedSyncService


@dataclass(slots=True)
class ApplicationRuntime:
    engine: Engine
    tasks: TaskService
    sync: SyncService
    directories: DirectoryService
    rules: RuleService
    overviews: TaskOverviewService
    auth: AuthService
    scheduler: TaskManager
    sync_worker: ThreadedSyncService

    def close(self) -> None:
        self.sync_worker.close()
        self.engine.dispose()

    async def aclose(self) -> None:
        await self.scheduler.shutdown()
        self.close()


def create_runtime(settings: AppSettings, *, migrate: bool = True) -> ApplicationRuntime:
    if migrate:
        upgrade_database(settings.database_path)
    engine = create_sqlite_engine(settings.database_path)
    unit_of_work_factory = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    policy = PathPolicy(settings.allowed_roots)
    scanner = FileSystemScanner(policy)
    executor = FileSystemExecutor(policy)
    directories = DirectoryService(policy)
    sync = SyncService(unit_of_work_factory, scanner, executor)
    sync_worker = ThreadedSyncService(sync)
    return ApplicationRuntime(
        engine=engine,
        tasks=TaskService(unit_of_work_factory, directories, scanner),
        sync=sync,
        directories=directories,
        rules=RuleService(),
        overviews=TaskOverviewService(unit_of_work_factory),
        auth=AuthService(unit_of_work_factory),
        scheduler=TaskManager(unit_of_work_factory, sync_worker),
        sync_worker=sync_worker,
    )
