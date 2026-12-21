"""Task configuration persistence tests."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from strmsync.infrastructure.database import TaskRepository, session_scope
from strmsync.infrastructure.database.models import NamingRuleRow, PathMappingRow
from tests.integration.database.helpers import make_task


def test_task_round_trip_and_update(session_factory: sessionmaker[Session]) -> None:
    original = make_task(priority=10)
    with session_scope(session_factory) as session:
        created = TaskRepository(session).save(
            original, create_destination_if_missing=True
        )
        task_id = created.id

    updated_config = make_task(priority=20)
    with session_scope(session_factory) as session:
        updated = TaskRepository(session).save(
            updated_config, create_destination_if_missing=False
        )

    with session_scope(session_factory) as session:
        repository = TaskRepository(session)
        loaded = repository.get(task_id)
        listed = repository.list()
        rule_count = session.scalar(select(func.count()).select_from(NamingRuleRow))
        mapping_count = session.scalar(select(func.count()).select_from(PathMappingRow))

    assert updated.id == task_id
    assert loaded is not None
    assert loaded.config == updated_config
    assert loaded.create_destination_if_missing is False
    assert listed == (loaded,)
    assert rule_count == 1
    assert mapping_count == 1


def test_tasks_are_isolated_and_delete_cascades(
    session_factory: sessionmaker[Session],
) -> None:
    with session_scope(session_factory) as session:
        repository = TaskRepository(session)
        first = repository.save(make_task(task_key="show-a"))
        repository.save(make_task(task_key="show-b"))

    with session_scope(session_factory) as session:
        repository = TaskRepository(session)
        assert [item.config.task_key for item in repository.list()] == ["show-a", "show-b"]
        assert repository.delete(first.id)

    with session_scope(session_factory) as session:
        assert [item.config.task_key for item in TaskRepository(session).list()] == ["show-b"]
        assert session.scalar(select(func.count()).select_from(NamingRuleRow)) == 1
