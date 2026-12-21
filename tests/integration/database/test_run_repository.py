"""Synchronization run and action log persistence tests."""

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from strmsync.domain import CreateTarget, OutputKind, PlanSummary
from strmsync.infrastructure.database import (
    SyncRunRepository,
    SyncRunStatus,
    TaskRepository,
    session_scope,
)
from strmsync.infrastructure.database.models import SyncActionLogRow
from strmsync.infrastructure.filesystem import (
    ActionExecution,
    ExecutionResult,
    ExecutionStatus,
)
from tests.integration.database.helpers import make_task


def test_run_and_action_results_are_recorded(
    session_factory: sessionmaker[Session],
) -> None:
    action = CreateTarget(
        episode=1,
        rule_key="video",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/Show [01].mp4\n",
    )
    result = ExecutionResult(
        (ActionExecution(action, ExecutionStatus.EXECUTED, "created target"),),
        dry_run=False,
    )
    with session_scope(session_factory) as session:
        task_id = TaskRepository(session).save(make_task()).id
        runs = SyncRunRepository(session)
        run_id = runs.start(task_id, dry_run=False, summary=PlanSummary(create_count=1))

    with session_scope(session_factory) as session:
        SyncRunRepository(session).finish(
            run_id, SyncRunStatus.SUCCEEDED, execution=result
        )

    with session_scope(session_factory) as session:
        stored = SyncRunRepository(session).get(run_id)
        logs = tuple(session.scalars(select(SyncActionLogRow)))

    assert stored is not None
    assert stored.status is SyncRunStatus.SUCCEEDED
    assert stored.finished_at is not None
    assert stored.summary.create_count == 1
    assert stored.actions[0].message == "created target"
    assert len(logs) == 1
    assert logs[0].action_type == "CreateTarget"
    assert logs[0].target_relative_path == "S01E01.strm"

    with session_scope(session_factory) as session:
        history = SyncRunRepository(session).list_for_task(task_id)
    assert history == (stored,)
