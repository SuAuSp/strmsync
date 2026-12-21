"""Directory browser and destination manager tests."""

from collections.abc import Callable
from pathlib import Path

import pytest

from strmsync.infrastructure.filesystem import (
    AllowedRoots,
    DirectoryBrowser,
    DirectoryManager,
    DirectoryScope,
    PathPolicy,
)
from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError


def _services(
    source: Path,
    destination: Path,
) -> tuple[DirectoryBrowser, DirectoryManager]:
    policy = PathPolicy(AllowedRoots((source,), (destination,)))
    return DirectoryBrowser(policy), DirectoryManager(policy)


def test_browser_returns_only_sorted_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Zulu").mkdir()
    (source / "alpha").mkdir()
    (source / "episode.mp4").write_text("video", encoding="utf-8")
    browser, _ = _services(source, destination)

    entries = browser.list_directories(DirectoryScope.SOURCE, source)

    assert [entry.name for entry in entries] == ["alpha", "Zulu"]


def test_browser_rejects_parent_outside_scope(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    browser, _ = _services(source, destination)

    with pytest.raises(DirectoryAccessError):
        browser.list_directories(DirectoryScope.SOURCE, outside)


def test_browser_omits_symlink_that_escapes_root(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    (source / "inside").mkdir()
    make_symlink(source / "escape", outside)
    browser, _ = _services(source, destination)

    entries = browser.list_directories(DirectoryScope.SOURCE, source)

    assert [entry.name for entry in entries] == ["inside"]


def test_destination_creation_dry_run_has_no_side_effect(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    _, manager = _services(source, destination)
    target = destination / "Show" / "S01"

    result = manager.create_destination(target, dry_run=True)

    assert result.would_create
    assert not result.created
    assert not target.exists()


def test_destination_creation_is_recursive_and_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    _, manager = _services(source, destination)
    target = destination / "Show" / "S01"

    first = manager.create_destination(target, dry_run=False)
    second = manager.create_destination(target, dry_run=False)

    assert target.is_dir()
    assert first.created
    assert not second.created


def test_destination_creation_rejects_outside_path(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    _, manager = _services(source, destination)

    with pytest.raises(DirectoryAccessError):
        manager.create_destination(outside / "Show", dry_run=False)
