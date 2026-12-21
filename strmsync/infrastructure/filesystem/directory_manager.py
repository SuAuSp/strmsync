"""Controlled destination-directory creation."""

from pathlib import Path

from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError
from strmsync.infrastructure.filesystem.models import DirectoryCreationResult, PathStatus
from strmsync.infrastructure.filesystem.path_policy import PathPolicy


class DirectoryManager:
    def __init__(self, policy: PathPolicy) -> None:
        self._policy = policy

    def create_destination(
        self,
        path: Path,
        *,
        dry_run: bool,
    ) -> DirectoryCreationResult:
        validation = self._policy.validate_destination(path)
        if validation.status is PathStatus.INVALID:
            raise DirectoryAccessError(validation.reason or f"invalid destination: {path}")
        if validation.status is PathStatus.EXISTING:
            return DirectoryCreationResult(validation.path, created=False, would_create=False)
        if dry_run:
            return DirectoryCreationResult(validation.path, created=False, would_create=True)

        try:
            validation.path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise DirectoryAccessError(
                f"cannot create destination directory: {validation.path}"
            ) from error

        final = self._policy.validate_destination(validation.path)
        if final.status is not PathStatus.EXISTING:
            raise DirectoryAccessError(final.reason or "created destination is not usable")
        return DirectoryCreationResult(final.path, created=True, would_create=False)

