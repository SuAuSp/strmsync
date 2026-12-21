"""Canonical path validation and allowed-root enforcement."""

import os
from collections.abc import Callable
from pathlib import Path

from strmsync.infrastructure.filesystem.exceptions import PathPolicyError
from strmsync.infrastructure.filesystem.models import (
    AllowedRoots,
    DirectoryScope,
    PathStatus,
    PathValidation,
)

type AccessCheck = Callable[[Path, int], bool]


def _default_access_check(path: Path, mode: int) -> bool:
    return os.access(path, mode)


class PathPolicy:
    """Restrict all file-system activity to explicitly configured roots."""

    def __init__(
        self,
        allowed_roots: AllowedRoots,
        *,
        access_check: AccessCheck = _default_access_check,
    ) -> None:
        self._access_check = access_check
        self._source_roots = self._prepare_roots(
            allowed_roots.source_roots,
            label="source",
        )
        self._destination_roots = self._prepare_roots(
            allowed_roots.destination_roots,
            label="destination",
        )

    @staticmethod
    def _prepare_roots(roots: tuple[Path, ...], *, label: str) -> tuple[Path, ...]:
        if not roots:
            raise PathPolicyError(f"at least one {label} root is required")
        prepared: list[Path] = []
        for root in roots:
            if not root.is_absolute():
                raise PathPolicyError(f"{label} root must be absolute: {root}")
            if ".." in root.parts:
                raise PathPolicyError(f"{label} root must not contain '..': {root}")
            try:
                resolved = root.resolve(strict=True)
            except OSError as error:
                raise PathPolicyError(f"{label} root does not exist: {root}") from error
            if not resolved.is_dir():
                raise PathPolicyError(f"{label} root is not a directory: {root}")
            if resolved not in prepared:
                prepared.append(resolved)
        return tuple(sorted(prepared, key=str))

    @property
    def source_roots(self) -> tuple[Path, ...]:
        return self._source_roots

    @property
    def destination_roots(self) -> tuple[Path, ...]:
        return self._destination_roots

    @staticmethod
    def _lexically_safe(path: Path) -> bool:
        return path.is_absolute() and ".." not in path.parts

    @staticmethod
    def _matching_root(path: Path, roots: tuple[Path, ...]) -> Path | None:
        matches = [root for root in roots if path == root or path.is_relative_to(root)]
        if not matches:
            return None
        return max(matches, key=lambda root: len(root.parts))

    def validate_source(self, path: Path) -> PathValidation:
        """Require an existing, readable directory under a source root."""
        if not self._lexically_safe(path):
            return PathValidation(path, PathStatus.INVALID, reason="path must be absolute and safe")
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return PathValidation(
                path,
                PathStatus.INVALID,
                reason="source directory does not exist",
            )
        root = self._matching_root(resolved, self._source_roots)
        if root is None:
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                reason="outside allowed source roots",
            )
        if not resolved.is_dir():
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                root,
                "source path is not a directory",
            )
        readable = self._access_check(resolved, os.R_OK | os.X_OK)
        if not readable:
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                root,
                "source directory is not readable",
            )
        return PathValidation(
            resolved,
            PathStatus.EXISTING,
            root,
            readable=True,
            writable=self._access_check(resolved, os.W_OK | os.X_OK),
        )

    def validate_destination(self, path: Path) -> PathValidation:
        """Accept an existing writable directory or a safely creatable descendant."""
        if not self._lexically_safe(path):
            return PathValidation(path, PathStatus.INVALID, reason="path must be absolute and safe")
        try:
            resolved = path.resolve(strict=False)
        except OSError:
            return PathValidation(
                path,
                PathStatus.INVALID,
                reason="destination path cannot be resolved",
            )
        root = self._matching_root(resolved, self._destination_roots)
        if root is None:
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                reason="outside allowed destination roots",
            )

        if resolved.exists():
            if not resolved.is_dir():
                return PathValidation(
                    resolved,
                    PathStatus.INVALID,
                    root,
                    "destination path is not a directory",
                )
            writable = self._access_check(resolved, os.W_OK | os.X_OK)
            if not writable:
                return PathValidation(
                    resolved,
                    PathStatus.INVALID,
                    root,
                    "destination directory is not writable",
                )
            return PathValidation(
                resolved,
                PathStatus.EXISTING,
                root,
                readable=self._access_check(resolved, os.R_OK | os.X_OK),
                writable=True,
            )

        ancestor = resolved.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        ancestor_root = self._matching_root(ancestor.resolve(strict=True), self._destination_roots)
        if ancestor_root is None or ancestor_root != root:
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                root,
                "nearest existing parent is outside allowed destination root",
            )
        if not ancestor.is_dir() or not self._access_check(ancestor, os.W_OK | os.X_OK):
            return PathValidation(
                resolved,
                PathStatus.INVALID,
                root,
                "nearest existing parent is not writable",
            )
        return PathValidation(
            resolved,
            PathStatus.CREATABLE,
            root,
            readable=False,
            writable=True,
        )

    def validate_directory(self, scope: DirectoryScope, path: Path) -> PathValidation:
        if scope is DirectoryScope.SOURCE:
            return self.validate_source(path)
        return self.validate_destination(path)

    def require_source(self, path: Path) -> Path:
        validation = self.validate_source(path)
        if not validation.valid:
            raise PathPolicyError(validation.reason or f"invalid source directory: {path}")
        return validation.path

    def require_existing_destination(self, path: Path) -> Path:
        validation = self.validate_destination(path)
        if validation.status is not PathStatus.EXISTING:
            raise PathPolicyError(validation.reason or f"destination does not exist: {path}")
        return validation.path
