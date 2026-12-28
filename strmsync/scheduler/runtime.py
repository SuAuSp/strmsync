"""Production clock, waiting, and synchronous-service adapters."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from strmsync.application import SyncOutcome, SyncService


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class EventWaiter:
    async def wait(self, wake_event: asyncio.Event, delay_seconds: float) -> bool:
        if delay_seconds <= 0:
            return False
        try:
            await asyncio.wait_for(wake_event.wait(), timeout=delay_seconds)
        except TimeoutError:
            return False
        return True


class ThreadedSyncService:
    """Keep blocking scans and SQLite work outside the asyncio event loop."""

    def __init__(self, service: SyncService, *, max_workers: int = 4) -> None:
        self._service = service
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="strmsync-scan"
        )

    async def scan_once(self, task_id: int) -> SyncOutcome:
        future = self._executor.submit(self._service.scan_once, task_id)
        # Poll the dedicated future without involving the event loop's
        # process-global executor; filesystem and SQLite work remain off-loop.
        while not future.done():
            await asyncio.sleep(0.01)
        return future.result()

    async def cleanup_managed_targets(self, task_id: int) -> SyncOutcome:
        future = self._executor.submit(self._service.cleanup_managed_targets, task_id)
        while not future.done():
            await asyncio.sleep(0.01)
        return future.result()

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)
