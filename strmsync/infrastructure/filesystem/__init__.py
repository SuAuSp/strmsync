"""Safe local file-system adapters."""

from strmsync.infrastructure.filesystem.directory_browser import DirectoryBrowser
from strmsync.infrastructure.filesystem.directory_manager import DirectoryManager
from strmsync.infrastructure.filesystem.executor import FileSystemExecutor
from strmsync.infrastructure.filesystem.models import (
    ActionExecution,
    AllowedRoots,
    DirectoryCreationResult,
    DirectoryEntry,
    DirectoryScope,
    ExecutionResult,
    ExecutionStatus,
    PathStatus,
    PathValidation,
)
from strmsync.infrastructure.filesystem.path_policy import PathPolicy
from strmsync.infrastructure.filesystem.scanner import FileSystemScanner

__all__ = [
    "ActionExecution",
    "AllowedRoots",
    "DirectoryBrowser",
    "DirectoryCreationResult",
    "DirectoryEntry",
    "DirectoryManager",
    "DirectoryScope",
    "ExecutionResult",
    "ExecutionStatus",
    "FileSystemExecutor",
    "FileSystemScanner",
    "PathPolicy",
    "PathStatus",
    "PathValidation",
]

