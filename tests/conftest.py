"""Shared isolated file-system fixtures."""

from collections.abc import Callable
from pathlib import Path

import pytest


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    """Return an isolated source directory for synchronization tests."""
    path = tmp_path / "source"
    path.mkdir()
    return path


@pytest.fixture
def destination_dir(tmp_path: Path) -> Path:
    """Return an isolated destination directory for synchronization tests."""
    path = tmp_path / "destination"
    path.mkdir()
    return path


@pytest.fixture
def make_symlink() -> Callable[[Path, Path], None]:
    """Return a helper that creates a symlink or skips when the host forbids it.

    Windows only allows symbolic links for elevated accounts or developer mode,
    so tests that depend on one must not fail on a regular developer machine.
    """

    def create(link: Path, target: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as error:
            pytest.skip(f"symbolic links are unavailable on this host: {error}")

    return create
