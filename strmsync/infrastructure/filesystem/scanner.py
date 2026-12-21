"""Non-recursive source-directory scanner."""

from pathlib import Path

from strmsync.domain import CurrentSnapshot, SourceFile
from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError
from strmsync.infrastructure.filesystem.path_policy import PathPolicy


class FileSystemScanner:
    """Build a stable domain snapshot without interpreting naming rules."""

    def __init__(self, policy: PathPolicy) -> None:
        self._policy = policy

    def scan(self, source_dir: Path) -> CurrentSnapshot:
        root = self._policy.require_source(source_dir)
        files: list[SourceFile] = []
        try:
            entries = tuple(root.iterdir())
        except OSError as error:
            raise DirectoryAccessError(f"cannot scan source directory: {root}") from error

        for entry in entries:
            try:
                if not entry.is_file():
                    continue
                resolved = entry.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    continue
                stat = resolved.stat()
            except OSError:
                # Files may disappear while a mounted or download directory is scanned.
                continue
            relative_path = entry.relative_to(root).as_posix()
            files.append(
                SourceFile(
                    relative_path=relative_path,
                    size=stat.st_size,
                    modified_ns=stat.st_mtime_ns,
                    fingerprint=f"{stat.st_size}:{stat.st_mtime_ns}",
                )
            )

        return CurrentSnapshot(
            files=tuple(sorted(files, key=lambda source: source.relative_path))
        )

