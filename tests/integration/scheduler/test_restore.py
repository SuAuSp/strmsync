"""Restore scheduling state through the SQLAlchemy Unit of Work."""

import asyncio
from pathlib import Path

from strmsync.application import SyncOutcome, SyncRunStatus
from strmsync.domain import SyncPlan
from strmsync.infrastructure.database import (
    Base,
    SqlAlchemyUnitOfWorkFactory,
    TaskRepository,
    create_session_factory,
    create_sqlite_engine,
    session_scope,
)
from strmsync.infrastructure.filesystem import ExecutionResult
from strmsync.scheduler import TaskManager
from tests.integration.database.helpers import make_task
from tests.unit.scheduler.fakes import FakeClock, ManualWaiter, yield_until


def test_enabled_schedule_is_restored_by_new_manager(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = create_sqlite_engine(tmp_path / "scheduler.sqlite3")
        Base.metadata.create_all(engine)
        session_factory = create_session_factory(engine)
        unit_of_work_factory = SqlAlchemyUnitOfWorkFactory(session_factory)
        with session_scope(session_factory) as session:
            stored = TaskRepository(session).save(make_task())

        class RecordingSyncService:
            def __init__(self) -> None:
                self.calls: list[int] = []

            async def scan_once(self, task_id: int) -> SyncOutcome:
                self.calls.append(task_id)
                return SyncOutcome(
                    stored,
                    1,
                    SyncPlan(),
                    ExecutionResult(dry_run=False),
                    SyncRunStatus.SUCCEEDED,
                )

            async def cleanup_managed_targets(self, task_id: int) -> SyncOutcome:
                return await self.scan_once(task_id)

        clock = FakeClock()
        first_waiter = ManualWaiter()
        first = TaskManager(
            unit_of_work_factory,
            RecordingSyncService(),
            clock=clock,
            waiter=first_waiter,
        )
        await first.start(stored.id, 60)
        await yield_until(lambda: len(first_waiter.pending) == 1)
        await first.shutdown()

        waiter = ManualWaiter()
        sync = RecordingSyncService()
        restored = TaskManager(
            unit_of_work_factory,
            sync,
            clock=clock,
            waiter=waiter,
        )
        await restored.restore()
        await yield_until(lambda: len(waiter.pending) == 1)
        clock.advance(60)
        waiter.expire_all()
        await yield_until(lambda: sync.calls == [stored.id])
        await restored.shutdown()
        engine.dispose()

    asyncio.run(scenario())
