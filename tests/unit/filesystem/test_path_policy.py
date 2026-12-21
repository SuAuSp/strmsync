"""Allowed-root and path validation tests."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from strmsync.infrastructure.filesystem import AllowedRoots, PathPolicy, PathStatus
from strmsync.infrastructure.filesystem.exceptions import PathPolicyError


def _policy(source_root: Path, destination_root: Path) -> PathPolicy:
    return PathPolicy(AllowedRoots((source_root,), (destination_root,)))


def test_existing_source_and_destination_are_valid(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    policy = _policy(source, destination)

    source_result = policy.validate_source(source)
    destination_result = policy.validate_destination(destination)

    assert source_result.status is PathStatus.EXISTING
    assert source_result.readable
    assert destination_result.status is PathStatus.EXISTING
    assert destination_result.writable


def test_source_must_exist_and_be_inside_allowed_root(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    policy = _policy(source, destination)

    assert policy.validate_source(source / "missing").status is PathStatus.INVALID
    assert policy.validate_source(outside).status is PathStatus.INVALID


def test_destination_may_be_creatable(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    policy = _policy(source, destination)

    result = policy.validate_destination(destination / "show" / "S01")

    assert result.status is PathStatus.CREATABLE
    assert result.writable


def test_relative_and_parent_traversal_paths_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    policy = _policy(source, destination)

    assert policy.validate_source(Path("source")).status is PathStatus.INVALID
    traversal = destination / ".." / "outside"
    assert policy.validate_destination(traversal).status is PathStatus.INVALID


def test_source_symlink_cannot_escape_allowed_root(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    make_symlink(source / "escape", outside)
    policy = _policy(source, destination)

    result = policy.validate_source(source / "escape")

    assert result.status is PathStatus.INVALID
    assert result.reason == "outside allowed source roots"


def test_destination_symlink_cannot_escape_allowed_root(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    source.mkdir()
    destination.mkdir()
    outside.mkdir()
    make_symlink(destination / "escape", outside)
    policy = _policy(source, destination)

    assert policy.validate_destination(destination / "escape" / "S01").status is PathStatus.INVALID


def test_injected_access_check_can_reject_unreadable_source(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()

    def deny_source(path: Path, mode: int) -> bool:
        return not (path == source.resolve() and mode == os.R_OK | os.X_OK)

    policy = PathPolicy(
        AllowedRoots((source,), (destination,)),
        access_check=deny_source,
    )
    result = policy.validate_source(source)

    assert result.status is PathStatus.INVALID
    assert result.reason == "source directory is not readable"


def test_policy_requires_existing_absolute_roots(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.mkdir()

    with pytest.raises(PathPolicyError, match="does not exist"):
        PathPolicy(AllowedRoots((tmp_path / "missing",), (existing,)))
    with pytest.raises(PathPolicyError, match="must be absolute"):
        PathPolicy(AllowedRoots((Path("relative"),), (existing,)))
