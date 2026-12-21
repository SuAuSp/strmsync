"""Models shared by the local file-system adapters."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from strmsync.domain import SyncAction


class DirectoryScope(StrEnum):
    SOURCE = "source"
    DESTINATION = "destination"


class PathStatus(StrEnum):
    EXISTING = "existing"
    CREATABLE = "creatable"
    INVALID = "invalid"


class ExecutionStatus(StrEnum):
    EXECUTED = "executed"
    SKIPPED = "skipped"
    DRY_RUN = "dry_run"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AllowedRoots:
    source_roots: tuple[Path, ...]
    destination_roots: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class PathValidation:
    path: Path
    status: PathStatus
    allowed_root: Path | None = None
    reason: str | None = None
    readable: bool = False
    writable: bool = False

    @property
    def valid(self) -> bool:
        return self.status is not PathStatus.INVALID


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    name: str
    path: Path
    readable: bool
    writable: bool


@dataclass(frozen=True, slots=True)
class DirectoryCreationResult:
    path: Path
    created: bool
    would_create: bool


@dataclass(frozen=True, slots=True)
class ActionExecution:
    action: SyncAction
    status: ExecutionStatus
    message: str

    @property
    def succeeded(self) -> bool:
        return self.status is not ExecutionStatus.FAILED


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    results: tuple[ActionExecution, ...] = field(default_factory=tuple)
    dry_run: bool = True
    destination_creation: DirectoryCreationResult | None = None

    @property
    def succeeded(self) -> bool:
        return all(result.succeeded for result in self.results)

    @property
    def failure_count(self) -> int:
        return sum(result.status is ExecutionStatus.FAILED for result in self.results)
