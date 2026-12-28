"""Injectable asynchronous scheduler dependencies."""

import asyncio
from datetime import datetime
from typing import Protocol

from strmsync.application import SyncOutcome


class ClockPort(Protocol):
    def now(self) -> datetime: ...


class WaiterPort(Protocol):
    async def wait(self, wake_event: asyncio.Event, delay_seconds: float) -> bool:
        """Return true when explicitly woken, false when the deadline expires."""
        ...


class AsyncSyncServicePort(Protocol):
    async def scan_once(self, task_id: int) -> SyncOutcome: ...

    async def cleanup_managed_targets(self, task_id: int) -> SyncOutcome: ...
