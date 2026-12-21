"""Persistent scheduling configuration tests."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from strmsync.infrastructure.database import (
    ScheduleRepository,
    TaskRepository,
    session_scope,
)
from tests.integration.database.helpers import make_task


def test_schedule_round_trip_and_enabled_listing(
    session_factory: sessionmaker[Session],
) -> None:
    next_run = datetime.now(UTC) + timedelta(minutes=10)
    with session_scope(session_factory) as session:
        tasks = TaskRepository(session)
        first = tasks.save(make_task(task_key="show-a"))
        second = tasks.save(make_task(task_key="show-b"))
        schedules = ScheduleRepository(session)
        schedules.save(
            first.id, enabled=True, interval_seconds=600, next_run_at=next_run
        )
        schedules.save(
            second.id, enabled=False, interval_seconds=1200, next_run_at=None
        )

    with session_scope(session_factory) as session:
        schedules = ScheduleRepository(session)
        loaded = schedules.get(first.id)
        enabled = schedules.list_enabled()

    assert loaded is not None
    assert loaded.enabled
    assert loaded.interval_seconds == 600
    assert loaded.next_run_at == next_run
    assert enabled == (loaded,)


def test_schedule_rejects_non_positive_interval(
    session_factory: sessionmaker[Session],
) -> None:
    with session_scope(session_factory) as session:
        task = TaskRepository(session).save(make_task())
        with pytest.raises(ValueError, match="positive"):
            ScheduleRepository(session).save(
                task.id, enabled=True, interval_seconds=0, next_run_at=None
            )


def test_schedule_is_deleted_with_task(session_factory: sessionmaker[Session]) -> None:
    with session_scope(session_factory) as session:
        tasks = TaskRepository(session)
        task = tasks.save(make_task())
        ScheduleRepository(session).save(
            task.id, enabled=True, interval_seconds=60, next_run_at=None
        )
        tasks.delete(task.id)

    with session_scope(session_factory) as session:
        assert ScheduleRepository(session).get(task.id) is None
