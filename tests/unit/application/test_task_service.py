"""Task preparation and mutation tests."""

from pathlib import Path

import pytest

from strmsync.application import TaskService
from strmsync.application.exceptions import (
    ConfirmationRequiredError,
    TaskPreparationError,
    UnsafeTaskUpdateError,
)
from strmsync.domain import ManagedTarget, OutputKind, PreviousState, SourceVersion
from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError
from tests.unit.application.fakes import FakeScanner, FakeStore, FakeUnitOfWorkFactory
from tests.unit.application.helpers import (
    make_directory_service,
    make_draft,
    one_episode_snapshot,
)


def test_prepare_create_is_non_mutating_and_reports_missing_destination(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    destination_root = tmp_path / "destination"
    destination = destination_root / "show" / "S01"
    source.mkdir()
    destination_root.mkdir()
    store = FakeStore()
    service = TaskService(
        FakeUnitOfWorkFactory(store),
        make_directory_service(source, destination_root),
        FakeScanner(one_episode_snapshot()),
    )

    preparation = service.prepare_create(
        make_draft(source, destination, allow_create=True)
    )

    assert preparation.valid
    assert preparation.plan is not None
    assert preparation.plan.summary.create_count == 1
    assert preparation.warnings == ("destination directory needs to be created",)
    assert not destination.exists()
    assert store.tasks == {}


def test_create_requires_confirmation_then_saves(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination_root = tmp_path / "destination"
    destination = destination_root / "show"
    source.mkdir()
    destination_root.mkdir()
    store = FakeStore()
    service = TaskService(
        FakeUnitOfWorkFactory(store),
        make_directory_service(source, destination_root),
        FakeScanner(one_episode_snapshot()),
    )
    draft = make_draft(source, destination, allow_create=True)

    with pytest.raises(ConfirmationRequiredError, match="task creation"):
        service.create_task(draft)
    with pytest.raises(ConfirmationRequiredError):
        service.create_task(draft, confirmed=True)
    assert not destination.exists()
    assert store.tasks == {}

    stored = service.create_task(
        draft, confirmed=True, confirm_destination_creation=True
    )
    assert destination.is_dir()
    assert stored.config == draft.config
    assert service.list_tasks() == (stored,)


def test_invalid_source_is_not_saved(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    destination = tmp_path / "destination"
    source_root.mkdir()
    destination.mkdir()
    store = FakeStore()
    service = TaskService(
        FakeUnitOfWorkFactory(store),
        make_directory_service(source_root, destination),
        FakeScanner(one_episode_snapshot()),
    )
    missing_source = source_root / "missing"

    with pytest.raises(TaskPreparationError):
        service.create_task(make_draft(missing_source, destination), confirmed=True)
    assert store.tasks == {}


def test_update_cannot_move_roots_after_state_exists(tmp_path: Path) -> None:
    source = tmp_path / "source"
    other_source = source / "other"
    destination = tmp_path / "destination"
    source.mkdir()
    other_source.mkdir()
    destination.mkdir()
    store = FakeStore()
    factory = FakeUnitOfWorkFactory(store)
    service = TaskService(
        factory,
        make_directory_service(source, destination),
        FakeScanner(one_episode_snapshot()),
    )
    stored = service.create_task(make_draft(source, destination), confirmed=True)
    store.states[stored.id] = PreviousState(
        (
            ManagedTarget(
                "S01E01.strm",
                1,
                "video",
                OutputKind.STRM,
                (SourceVersion("Show [01].mp4", "10:100"),),
                "Show [01].mp4",
            ),
        )
    )

    with pytest.raises(UnsafeTaskUpdateError):
        service.update_task(
            stored.id,
            make_draft(other_source, destination),
            confirmed=True,
        )


def test_directory_creation_failure_does_not_save_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    destination_root = tmp_path / "destination"
    destination = destination_root / "show"
    source.mkdir()
    destination_root.mkdir()
    store = FakeStore()
    directories = make_directory_service(source, destination_root)

    def fail_creation(path: Path, *, confirmed: bool) -> object:
        raise DirectoryAccessError("creation failed")

    monkeypatch.setattr(directories, "create_destination", fail_creation)
    service = TaskService(
        FakeUnitOfWorkFactory(store),
        directories,
        FakeScanner(one_episode_snapshot()),
    )

    with pytest.raises(DirectoryAccessError, match="creation failed"):
        service.create_task(
            make_draft(source, destination, allow_create=True),
            confirmed=True,
            confirm_destination_creation=True,
        )
    assert store.tasks == {}
    assert not destination.exists()
