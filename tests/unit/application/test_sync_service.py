"""Synchronization orchestration tests."""

from pathlib import Path

import pytest

from strmsync.application import SyncRunStatus, SyncService
from strmsync.application.exceptions import SyncExecutionError
from strmsync.domain import CreateTarget, CurrentSnapshot, OutputKind
from strmsync.infrastructure.filesystem import (
    ActionExecution,
    ExecutionResult,
    ExecutionStatus,
)
from tests.unit.application.fakes import (
    FakeExecutor,
    FakeScanner,
    FakeStore,
    FakeTaskRepository,
    FakeUnitOfWorkFactory,
)
from tests.unit.application.helpers import make_draft, one_episode_snapshot


def _stored_task(store: FakeStore, tmp_path: Path) -> int:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir(parents=True)
    destination.mkdir(parents=True)
    return FakeTaskRepository(store).save(
        make_draft(source, destination, task_key=tmp_path.name).config
    ).id


def test_preview_does_not_execute_or_persist_state(tmp_path: Path) -> None:
    store = FakeStore()
    task_id = _stored_task(store, tmp_path)
    executor = FakeExecutor()
    service = SyncService(
        FakeUnitOfWorkFactory(store), FakeScanner(one_episode_snapshot()), executor
    )

    preview = service.preview(task_id)

    assert preview.plan.summary.create_count == 1
    assert executor.calls == 0
    assert store.states == {}
    assert store.runs == {}


def test_successful_scan_persists_projected_state_and_run(tmp_path: Path) -> None:
    store = FakeStore()
    task_id = _stored_task(store, tmp_path)
    service = SyncService(
        FakeUnitOfWorkFactory(store),
        FakeScanner(one_episode_snapshot()),
        FakeExecutor(ExecutionResult(dry_run=False)),
    )

    outcome = service.scan_once(task_id)

    assert outcome.succeeded
    assert store.states[task_id] == outcome.plan.projected_state
    assert store.snapshots[task_id] == one_episode_snapshot()
    assert store.runs[outcome.run_id].status is SyncRunStatus.SUCCEEDED


def test_executor_exception_records_failure_without_state(tmp_path: Path) -> None:
    store = FakeStore()
    task_id = _stored_task(store, tmp_path)
    service = SyncService(
        FakeUnitOfWorkFactory(store),
        FakeScanner(one_episode_snapshot()),
        FakeExecutor(error=RuntimeError("write failed")),
    )

    with pytest.raises(SyncExecutionError, match="write failed"):
        service.scan_once(task_id)

    assert task_id not in store.states
    assert next(iter(store.runs.values())).status is SyncRunStatus.FAILED


def test_failed_result_does_not_pollute_another_task(tmp_path: Path) -> None:
    store = FakeStore()
    failed_id = _stored_task(store, tmp_path / "failed")
    successful_id = _stored_task(store, tmp_path / "successful")
    action = CreateTarget(
        episode=1,
        rule_key="video",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/Show [01].mp4\n",
    )
    failed_result = ExecutionResult(
        (ActionExecution(action, ExecutionStatus.FAILED, "target refused"),),
        dry_run=False,
    )
    factory = FakeUnitOfWorkFactory(store)

    failed = SyncService(
        factory, FakeScanner(one_episode_snapshot()), FakeExecutor(failed_result)
    ).scan_once(failed_id)
    successful = SyncService(
        factory,
        FakeScanner(one_episode_snapshot()),
        FakeExecutor(ExecutionResult(dry_run=False)),
    ).scan_once(successful_id)

    assert failed.status is SyncRunStatus.FAILED
    assert failed_id not in store.states
    assert successful.status is SyncRunStatus.SUCCEEDED
    assert successful_id in store.states


def test_scanner_failure_records_failed_run_without_changing_state(tmp_path: Path) -> None:
    class FailingScanner(FakeScanner):
        def scan(self, source_dir: Path) -> CurrentSnapshot:
            raise RuntimeError("source directory does not exist")

    store = FakeStore()
    task_id = _stored_task(store, tmp_path)
    service = SyncService(
        FakeUnitOfWorkFactory(store),
        FailingScanner(one_episode_snapshot()),
        FakeExecutor(ExecutionResult(dry_run=False)),
    )

    with pytest.raises(RuntimeError, match="source directory does not exist"):
        service.scan_once(task_id)

    assert len(store.runs) == 1
    recorded = next(iter(store.runs.values()))
    assert recorded.status is SyncRunStatus.FAILED
    assert recorded.error == "source directory does not exist"
    assert task_id not in store.states
