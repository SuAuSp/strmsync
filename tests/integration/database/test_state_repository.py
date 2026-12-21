"""Current and historical synchronization state tests."""

from sqlalchemy.orm import Session, sessionmaker

from strmsync.domain import (
    CurrentSnapshot,
    ManagedTarget,
    OutputKind,
    PreviousState,
    SourceFile,
    SourceVersion,
)
from strmsync.infrastructure.database import StateRepository, TaskRepository, session_scope
from tests.integration.database.helpers import make_task


def test_state_round_trip_and_replacement(session_factory: sessionmaker[Session]) -> None:
    current = CurrentSnapshot(
        (
            SourceFile("Show [01] v1.mp4", 10, 100, "10:100"),
            SourceFile("Show [01] v2.mp4", 20, 200, "20:200"),
        )
    )
    projected = PreviousState(
        (
            ManagedTarget(
                target_relative_path="S01E01.strm",
                episode=1,
                rule_key="video",
                output_kind=OutputKind.STRM,
                versions=(
                    SourceVersion("Show [01] v1.mp4", "10:100"),
                    SourceVersion("Show [01] v2.mp4", "20:200"),
                ),
                active_source="Show [01] v2.mp4",
            ),
        )
    )

    with session_scope(session_factory) as session:
        task_id = TaskRepository(session).save(make_task()).id
        StateRepository(session).replace_state(task_id, current, projected)

    with session_scope(session_factory) as session:
        repository = StateRepository(session)
        assert repository.get_current_snapshot(task_id) == current
        assert repository.get_previous_state(task_id) == projected
        repository.replace_state(task_id, CurrentSnapshot(), PreviousState())

    with session_scope(session_factory) as session:
        repository = StateRepository(session)
        assert repository.get_current_snapshot(task_id) == CurrentSnapshot()
        assert repository.get_previous_state(task_id) == PreviousState()
