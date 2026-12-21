"""Source scanner behavior tests."""

from collections.abc import Callable
from pathlib import Path

from strmsync.infrastructure.filesystem import AllowedRoots, FileSystemScanner, PathPolicy


def _scanner(source: Path, destination: Path) -> FileSystemScanner:
    return FileSystemScanner(PathPolicy(AllowedRoots((source,), (destination,))))


def test_scanner_returns_sorted_first_level_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "z.mp4").write_bytes(b"z")
    (source / "a.mp4").write_bytes(b"abc")
    nested = source / "nested"
    nested.mkdir()
    (nested / "hidden.mp4").write_bytes(b"nested")

    snapshot = _scanner(source, destination).scan(source)

    assert [item.relative_path for item in snapshot.files] == ["a.mp4", "z.mp4"]
    assert snapshot.files[0].size == 3
    assert snapshot.files[0].fingerprint is not None


def test_scanner_omits_file_symlink_that_escapes_task_root(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outside = tmp_path / "outside.mp4"
    source.mkdir()
    destination.mkdir()
    outside.write_bytes(b"outside")
    make_symlink(source / "escape.mp4", outside)

    snapshot = _scanner(source, destination).scan(source)

    assert snapshot.files == ()
