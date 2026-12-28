"""Deterministic scheduler dependencies without real sleeping or file scans."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from strmsync.application import SyncOutcome, SyncRunStatus
from strmsync.domain import SyncPlan
from strmsync.infrastructure.filesystem import ExecutionResult
from tests.unit.application.fakes import FakeStore


class FakeClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 9, 9, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> None:
        self.current += timedelta(seconds=seconds)


class ManualWaiter:
    def __init__(self) -> None:
        self.pending: list[asyncio.Future[None]] = []

    async def wait(self, wake_event: asyncio.Event, delay_seconds: float) -> bool:
        if delay_seconds <= 0:
            return False
        if wake_event.is_set():
            return True
        loop = asyncio.get_running_loop()
        expiry: asyncio.Future[None] = loop.create_future()
        self.pending.append(expiry)
        wake = asyncio.create_task(wake_event.wait())
        done, _ = await asyncio.wait((expiry, wake), return_when=asyncio.FIRST_COMPLETED)
        if expiry in self.pending:
            self.pending.remove(expiry)
        if wake in done:
            if not expiry.done():
                expiry.cancel()
            return True
        wake.cancel()
        await asyncio.gather(wake, return_exceptions=True)
        return False

    def expire_all(self) -> None:
        for pending in tuple(self.pending):
            if not pending.done():
                pending.set_result(None)


class FakeAsyncSyncService:
    def __init__(self, store: FakeStore) -> None:
        self.store = store
        self.calls: list[int] = []
        self.failures: set[int] = set()
        self.gate: asyncio.Event | None = None
        self.active = 0
        self.max_active = 0
        self.active_by_task: dict[int, int] = {}
        self.max_active_by_task: dict[int, int] = {}

    async def scan_once(self, task_id: int) -> SyncOutcome:
        self.calls.append(task_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        task_active = self.active_by_task.get(task_id, 0) + 1
        self.active_by_task[task_id] = task_active
        self.max_active_by_task[task_id] = max(
            self.max_active_by_task.get(task_id, 0), task_active
        )
        try:
            if self.gate is not None:
                await self.gate.wait()
            if task_id in self.failures:
                raise RuntimeError(f"task {task_id} failed")
            return SyncOutcome(
                self.store.tasks[task_id],
                len(self.calls),
                SyncPlan(),
                ExecutionResult(dry_run=False),
                SyncRunStatus.SUCCEEDED,
            )
        finally:
            self.active -= 1
            self.active_by_task[task_id] -= 1

    async def cleanup_managed_targets(self, task_id: int) -> SyncOutcome:
        return await self.scan_once(task_id)


async def yield_until(predicate: Callable[[], bool], *, turns: int = 20) -> None:
    for _ in range(turns):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition was not reached")
