"""Application facade for safe server-side directory operations."""

from pathlib import Path

from strmsync.application.exceptions import ConfirmationRequiredError
from strmsync.infrastructure.filesystem import (
    DirectoryBrowser,
    DirectoryCreationResult,
    DirectoryEntry,
    DirectoryManager,
    DirectoryScope,
    PathPolicy,
    PathValidation,
)


class DirectoryService:
    def __init__(self, policy: PathPolicy) -> None:
        self._policy = policy
        self._browser = DirectoryBrowser(policy)
        self._manager = DirectoryManager(policy)

    def roots(self, scope: DirectoryScope) -> tuple[DirectoryEntry, ...]:
        return self._browser.roots(scope)

    def browse(self, scope: DirectoryScope, parent: Path) -> tuple[DirectoryEntry, ...]:
        return self._browser.list_directories(scope, parent)

    def validate_source(self, path: Path) -> PathValidation:
        return self._policy.validate_source(path)

    def validate_destination(self, path: Path) -> PathValidation:
        return self._policy.validate_destination(path)

    def create_destination(
        self, path: Path, *, confirmed: bool
    ) -> DirectoryCreationResult:
        if not confirmed:
            raise ConfirmationRequiredError("destination creation requires confirmation")
        return self._manager.create_destination(path, dry_run=False)
