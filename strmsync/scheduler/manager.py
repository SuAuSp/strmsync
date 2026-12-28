"""Persistent, per-task asyncio scheduling without overlapping scans."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta

from strmsync.application import ScheduleState, SyncOutcome
from strmsync.application.exceptions import TaskNotFoundError
from strmsync.application.ports import UnitOfWorkFactory
from strmsync.scheduler.exceptions import ScheduleNotFoundError, SchedulerClosedError
from strmsync.scheduler.ports import AsyncSyncServicePort, ClockPort, WaiterPort
from strmsync.scheduler.runtime import EventWaiter, SystemClock


@dataclass(frozen=True, slots=True)
class ManagedScheduleStatus:
    schedule: ScheduleState
    runner_active: bool
    scan_active: bool


class TaskManager:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        sync_service: AsyncSyncServicePort,
        *,
        clock: ClockPort | None = None,
        waiter: WaiterPort | None = None,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._sync_service = sync_service
        self._clock = clock or SystemClock()
        self._waiter = waiter or EventWaiter()
        self._runners: dict[int, asyncio.Task[None]] = {}
        self._wake_events: dict[int, asyncio.Event] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._manual_scans: set[asyncio.Task[object]] = set()
        self._closing = False

    async def restore(self) -> None:
        self._require_open()
        with self._unit_of_work_factory() as unit_of_work:
            schedules = unit_of_work.schedules.list_enabled()
        for schedule in schedules:
            self._spawn(schedule.task_id)

    async def start(self, task_id: int, interval_seconds: int) -> ScheduleState:
        self._require_open()
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be positive")
        self._require_task(task_id)
        next_run_at = self._clock.now() + timedelta(seconds=interval_seconds)
        async with self._lock(task_id):
            with self._unit_of_work_factory() as unit_of_work:
                schedule = unit_of_work.schedules.save(
                    task_id,
                    enabled=True,
                    interval_seconds=interval_seconds,
                    next_run_at=next_run_at,
                )
                unit_of_work.commit()
        self._event(task_id).set()
        self._spawn(task_id)
        return schedule

    async def pause(self, task_id: int) -> ScheduleState:
        self._require_open()
        self._require_task(task_id)
        async with self._lock(task_id):
            with self._unit_of_work_factory() as unit_of_work:
                current = unit_of_work.schedules.get(task_id)
                if current is None:
                    raise ScheduleNotFoundError(f"schedule does not exist: {task_id}")
                paused = unit_of_work.schedules.save(
                    task_id,
                    enabled=False,
                    interval_seconds=current.interval_seconds,
                    next_run_at=None,
                )
                unit_of_work.commit()
        self._event(task_id).set()
        runner = self._runners.get(task_id)
        if runner is not None and runner is not asyncio.current_task():
            await asyncio.shield(runner)
        return paused

    async def scan_now(self, task_id: int) -> SyncOutcome:
        self._require_open()
        self._require_task(task_id)
        current_task = asyncio.current_task()
        if current_task is not None:
            self._manual_scans.add(current_task)
        try:
            async with self._lock(task_id):
                self._require_open()
                return await self._sync_service.scan_once(task_id)
        finally:
            if current_task is not None:
                self._manual_scans.discard(current_task)

    async def cleanup_now(self, task_id: int) -> SyncOutcome:
        self._require_open()
        self._require_task(task_id)
        current_task = asyncio.current_task()
        if current_task is not None:
            self._manual_scans.add(current_task)
        try:
            async with self._lock(task_id):
                self._require_open()
                return await self._sync_service.cleanup_managed_targets(task_id)
        finally:
            if current_task is not None:
                self._manual_scans.discard(current_task)

    async def status(self, task_id: int) -> ManagedScheduleStatus:
        self._require_task(task_id)
        with self._unit_of_work_factory() as unit_of_work:
            schedule = unit_of_work.schedules.get(task_id)
        if schedule is None:
            raise ScheduleNotFoundError(f"schedule does not exist: {task_id}")
        runner = self._runners.get(task_id)
        return ManagedScheduleStatus(
            schedule=schedule,
            runner_active=runner is not None and not runner.done(),
            scan_active=self._lock(task_id).locked(),
        )

    async def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        for event in self._wake_events.values():
            event.set()
        runners = tuple(self._runners.values())
        if runners:
            await asyncio.gather(*runners, return_exceptions=True)
        manual_scans = tuple(self._manual_scans)
        if manual_scans:
            await asyncio.gather(*manual_scans, return_exceptions=True)
        self._runners.clear()
        self._manual_scans.clear()
        self._wake_events.clear()
        self._locks.clear()

    async def _run(self, task_id: int) -> None:
        while not self._closing:
            wake_event = self._event(task_id)
            wake_event.clear()
            schedule = self._get_schedule(task_id)
            if schedule is None or not schedule.enabled:
                return
            next_run_at = schedule.next_run_at or self._clock.now()
            delay = max(0.0, (next_run_at - self._clock.now()).total_seconds())
            if await self._waiter.wait(wake_event, delay):
                continue
            if self._closing:
                return
            async with self._lock(task_id):
                latest = self._get_schedule(task_id)
                if latest is None or not latest.enabled:
                    return
                with suppress(Exception):
                    # SyncService records the failed run; this task remains scheduled.
                    await self._sync_service.scan_once(task_id)
                latest = self._get_schedule(task_id)
                if latest is None or not latest.enabled:
                    return
                with self._unit_of_work_factory() as unit_of_work:
                    unit_of_work.schedules.save(
                        task_id,
                        enabled=True,
                        interval_seconds=latest.interval_seconds,
                        next_run_at=self._clock.now()
                        + timedelta(seconds=latest.interval_seconds),
                    )
                    unit_of_work.commit()

    def _spawn(self, task_id: int) -> None:
        runner = self._runners.get(task_id)
        if runner is None or runner.done():
            self._runners[task_id] = asyncio.create_task(
                self._run(task_id), name=f"strmsync-task-{task_id}"
            )

    def _require_task(self, task_id: int) -> None:
        with self._unit_of_work_factory() as unit_of_work:
            if unit_of_work.tasks.get(task_id) is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")

    def _get_schedule(self, task_id: int) -> ScheduleState | None:
        with self._unit_of_work_factory() as unit_of_work:
            return unit_of_work.schedules.get(task_id)

    def _event(self, task_id: int) -> asyncio.Event:
        return self._wake_events.setdefault(task_id, asyncio.Event())

    def _lock(self, task_id: int) -> asyncio.Lock:
        return self._locks.setdefault(task_id, asyncio.Lock())

    def _require_open(self) -> None:
        if self._closing:
            raise SchedulerClosedError("task manager is shut down")
