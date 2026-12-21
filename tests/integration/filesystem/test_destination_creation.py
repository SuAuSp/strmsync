"""Executor handling for missing destination roots."""

from pathlib import Path

import pytest

from strmsync.domain import CreateTarget, OutputKind
from strmsync.infrastructure.filesystem import AllowedRoots, FileSystemExecutor, PathPolicy
from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError
from tests.integration.filesystem.helpers import make_task


def _action() -> CreateTarget:
    return CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/source/Show [01].mp4\n",
    )


def test_dry_run_does_not_create_missing_destination(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "emby"
    destination = allowed_destination / "Show" / "S01"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    executor = FileSystemExecutor(
        PathPolicy(AllowedRoots((source,), (allowed_destination,)))
    )

    result = executor.execute(task, (_action(),), dry_run=True)

    assert result.succeeded
    assert result.destination_creation is not None
    assert result.destination_creation.would_create
    assert not destination.exists()


def test_apply_requires_explicit_destination_creation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "emby"
    destination = allowed_destination / "Show" / "S01"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    executor = FileSystemExecutor(
        PathPolicy(AllowedRoots((source,), (allowed_destination,)))
    )

    with pytest.raises(DirectoryAccessError, match="explicit creation"):
        executor.execute(task, (_action(),), dry_run=False)

    assert not destination.exists()


def test_apply_can_create_destination_when_explicitly_allowed(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "emby"
    destination = allowed_destination / "Show" / "S01"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    executor = FileSystemExecutor(
        PathPolicy(AllowedRoots((source,), (allowed_destination,)))
    )

    result = executor.execute(
        task,
        (_action(),),
        dry_run=False,
        create_destination=True,
    )

    assert result.succeeded
    assert result.destination_creation is not None
    assert result.destination_creation.created
    assert (destination / "S01E01.strm").is_file()
