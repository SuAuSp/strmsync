"""Errors raised by local file-system adapters."""


class FileSystemAdapterError(Exception):
    """Base class for controlled file-system adapter failures."""


class PathPolicyError(FileSystemAdapterError):
    """Raised when a requested path is outside the configured safety policy."""


class DirectoryAccessError(FileSystemAdapterError):
    """Raised when an allowed directory cannot be read, written, or created."""

