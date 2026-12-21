"""Server-side directory listing constrained by :class:`PathPolicy`."""

import os
from pathlib import Path

from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError
from strmsync.infrastructure.filesystem.models import DirectoryEntry, DirectoryScope, PathStatus
from strmsync.infrastructure.filesystem.path_policy import PathPolicy


class DirectoryBrowser:
    def __init__(self, policy: PathPolicy) -> None:
        self._policy = policy

    def list_directories(
        self,
        scope: DirectoryScope,
        parent: Path,
    ) -> tuple[DirectoryEntry, ...]:
        validation = self._policy.validate_directory(scope, parent)
        if validation.status is not PathStatus.EXISTING:
            raise DirectoryAccessError(validation.reason or f"cannot browse directory: {parent}")

        entries: list[DirectoryEntry] = []
        try:
            children = tuple(validation.path.iterdir())
        except OSError as error:
            raise DirectoryAccessError(f"cannot list directory: {validation.path}") from error

        for child in children:
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            child_validation = self._policy.validate_directory(scope, child)
            if child_validation.status is not PathStatus.EXISTING:
                continue
            entries.append(
                DirectoryEntry(
                    name=child.name,
                    path=child_validation.path,
                    readable=child_validation.readable,
                    writable=child_validation.writable,
                )
            )

        return tuple(sorted(entries, key=lambda item: (item.name.casefold(), item.name)))

    def roots(self, scope: DirectoryScope) -> tuple[DirectoryEntry, ...]:
        roots = (
            self._policy.source_roots
            if scope is DirectoryScope.SOURCE
            else self._policy.destination_roots
        )
        return tuple(
            DirectoryEntry(
                name=root.name or str(root),
                path=root,
                readable=os.access(root, os.R_OK | os.X_OK),
                writable=os.access(root, os.W_OK | os.X_OK),
            )
            for root in roots
        )

