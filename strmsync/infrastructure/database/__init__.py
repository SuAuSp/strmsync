"""SQLite persistence adapters."""

from strmsync.infrastructure.database.engine import (
    SessionFactory,
    create_session_factory,
    create_sqlite_engine,
    session_scope,
)
from strmsync.infrastructure.database.migrations import (
    check_database_schema,
    downgrade_database,
    upgrade_database,
)
from strmsync.infrastructure.database.models import Base
from strmsync.infrastructure.database.records import (
    StoredActionLog,
    StoredSyncRun,
    StoredTask,
    SyncRunStatus,
)
from strmsync.infrastructure.database.repositories import (
    ScheduleRepository,
    StateRepository,
    SyncRunRepository,
    TaskRepository,
)
from strmsync.infrastructure.database.unit_of_work import (
    SqlAlchemyUnitOfWork,
    SqlAlchemyUnitOfWorkFactory,
)

__all__ = [
    "Base",
    "SessionFactory",
    "StateRepository",
    "ScheduleRepository",
    "StoredActionLog",
    "StoredSyncRun",
    "StoredTask",
    "SyncRunRepository",
    "SyncRunStatus",
    "SqlAlchemyUnitOfWork",
    "SqlAlchemyUnitOfWorkFactory",
    "TaskRepository",
    "create_session_factory",
    "create_sqlite_engine",
    "check_database_schema",
    "downgrade_database",
    "session_scope",
    "upgrade_database",
]
