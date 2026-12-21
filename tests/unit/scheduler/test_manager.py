"""TaskManager concurrency, lifecycle, and recovery tests."""

import asyncio
from datetime import timedelta

from strmsync.application import ScheduleState
from strmsync.scheduler import TaskManager
from tests.integration.database.helpers import make_task
from tests.unit.application.fakes import (
    FakeStore,
    FakeTaskRepository,
    FakeUnitOfWorkFactory,
)
from tests.unit.scheduler.fakes import (
    FakeAsyncSyncService,
    FakeClock,
    ManualWaiter,
    yield_until,
)


def _add_task(store: FakeStore, key: str) -> int:
    return FakeTaskRepository(store).save(make_task(task_key=key)).id


def test_scheduled_scan_advances_next_run_without_real_sleep() -> None:
    async def scenario() -> None:
        store = FakeStore()
        task_id = _add_task(store, "show-a")
        clock = FakeClock()
        waiter = ManualWaiter()
        sync = FakeAsyncSyncService(store)
        manager = TaskManager(
            FakeUnitOfWorkFactory(store), sync, clock=clock, waiter=waiter
        )
        await manager.start(task_id, 60)
        await yield_until(lambda: len(waiter.pending) == 1)

        clock.advance(60)
        waiter.expire_all()
        await yield_until(lambda: sync.calls == [task_id])
        await yield_until(lambda: len(waiter.pending) == 1)

        schedule = store.schedules[task_id]
        assert schedule.next_run_at == clock.now() + timedelta(seconds=60)
        await manager.shutdown()

    asyncio.run(scenario())


def test_same_task_never_overlaps_but_different_tasks_can() -> None:
    async def scenario() -> None:
        store = FakeStore()
        first = _add_task(store, "show-a")
        second = _add_task(store, "show-b")
        sync = FakeAsyncSyncService(store)
        sync.gate = asyncio.Event()
        manager = TaskManager(FakeUnitOfWorkFactory(store), sync)

        same_a = asyncio.create_task(manager.scan_now(first))
        same_b = asyncio.create_task(manager.scan_now(first))
        other = asyncio.create_task(manager.scan_now(second))
        await yield_until(lambda: sync.active == 2)
        assert sync.max_active_by_task[first] == 1
        assert sync.max_active == 2

        sync.gate.set()
        await asyncio.gather(same_a, same_b, other)
        assert sync.max_active_by_task[first] == 1
        await manager.shutdown()

    asyncio.run(scenario())


def test_pause_prevents_pending_scan() -> None:
    async def scenario() -> None:
        store = FakeStore()
        task_id = _add_task(store, "show-a")
        waiter = ManualWaiter()
        sync = FakeAsyncSyncService(store)
        manager = TaskManager(
            FakeUnitOfWorkFactory(store), sync, clock=FakeClock(), waiter=waiter
        )
        await manager.start(task_id, 60)
        await yield_until(lambda: len(waiter.pending) == 1)

        paused = await manager.pause(task_id)

        assert not paused.enabled
        assert paused.next_run_at is None
        assert sync.calls == []
        await manager.shutdown()

    asyncio.run(scenario())


def test_restore_and_failure_isolation() -> None:
    async def scenario() -> None:
        store = FakeStore()
        first = _add_task(store, "show-a")
        second = _add_task(store, "show-b")
        clock = FakeClock()
        waiter = ManualWaiter()
        store.schedules[first] = ScheduleState(first, True, 30, clock.now(), clock.now())
        store.schedules[second] = ScheduleState(second, True, 30, clock.now(), clock.now())
        sync = FakeAsyncSyncService(store)
        sync.failures.add(first)
        manager = TaskManager(
            FakeUnitOfWorkFactory(store), sync, clock=clock, waiter=waiter
        )

        await manager.restore()
        await yield_until(lambda: len(sync.calls) == 2)

        assert set(sync.calls) == {first, second}
        assert store.schedules[first].enabled
        assert store.schedules[second].enabled
        await manager.shutdown()

    asyncio.run(scenario())


def test_shutdown_waits_for_active_manual_scan() -> None:
    async def scenario() -> None:
        store = FakeStore()
        task_id = _add_task(store, "show-a")
        sync = FakeAsyncSyncService(store)
        sync.gate = asyncio.Event()
        manager = TaskManager(FakeUnitOfWorkFactory(store), sync)
        scan = asyncio.create_task(manager.scan_now(task_id))
        await yield_until(lambda: sync.active == 1)

        shutdown = asyncio.create_task(manager.shutdown())
        await asyncio.sleep(0)
        assert not shutdown.done()
        sync.gate.set()
        await scan
        await shutdown

    asyncio.run(scenario())
