"""SQLAlchemy implementation of the application Unit of Work port."""

from types import TracebackType
from typing import Self

from sqlalchemy.orm import Session

from strmsync.infrastructure.database.engine import SessionFactory
from strmsync.infrastructure.database.repositories import (
    AdminAccountRepository,
    AIPreferencesRepository,
    ScheduleRepository,
    StateRepository,
    SyncRunRepository,
    TaskRepository,
)


class SqlAlchemyUnitOfWork:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None
        self.tasks: TaskRepository
        self.states: StateRepository
        self.runs: SyncRunRepository
        self.schedules: ScheduleRepository
        self.admin_accounts: AdminAccountRepository
        self.ai_preferences: AIPreferencesRepository

    def __enter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("unit of work is already active")
        self._session = self._session_factory()
        self.tasks = TaskRepository(self._session)
        self.states = StateRepository(self._session)
        self.runs = SyncRunRepository(self._session)
        self.schedules = ScheduleRepository(self._session)
        self.admin_accounts = AdminAccountRepository(self._session)
        self.ai_preferences = AIPreferencesRepository(self._session)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            self._session.rollback()
        finally:
            self._session.close()
            self._session = None

    def commit(self) -> None:
        self._require_session().commit()

    def rollback(self) -> None:
        self._require_session().rollback()

    def _require_session(self) -> Session:
        if self._session is None:
            raise RuntimeError("unit of work is not active")
        return self._session


class SqlAlchemyUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)
