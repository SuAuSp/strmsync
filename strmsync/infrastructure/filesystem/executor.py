"""Execute domain actions against a policy-constrained local file system."""

import filecmp
import os
import shutil
import tempfile
from pathlib import Path

from strmsync.domain import (
    CreateTarget,
    DeleteTarget,
    FallbackTarget,
    OutputKind,
    RemoveHistoricalVersion,
    SyncAction,
    TaskConfig,
    UpdateTarget,
)
from strmsync.domain.validation import is_safe_relative_path
from strmsync.infrastructure.filesystem.directory_manager import DirectoryManager
from strmsync.infrastructure.filesystem.exceptions import DirectoryAccessError, PathPolicyError
from strmsync.infrastructure.filesystem.models import (
    ActionExecution,
    ExecutionResult,
    ExecutionStatus,
    PathStatus,
)
from strmsync.infrastructure.filesystem.path_policy import PathPolicy


class FileSystemExecutor:
    """Apply planner actions, with dry-run enabled by default."""

    def __init__(self, policy: PathPolicy) -> None:
        self._policy = policy
        self._directory_manager = DirectoryManager(policy)

    def execute(
        self,
        task: TaskConfig,
        actions: tuple[SyncAction, ...],
        *,
        dry_run: bool = True,
        create_destination: bool = False,
        overwrite_existing: bool = False,
    ) -> ExecutionResult:
        source_root = self._policy.require_source(Path(task.source_root))
        destination_validation = self._policy.validate_destination(Path(task.destination_root))
        destination_creation = None
        if destination_validation.status is PathStatus.INVALID:
            raise DirectoryAccessError(
                destination_validation.reason or "invalid destination directory"
            )
        if destination_validation.status is PathStatus.CREATABLE:
            if not dry_run and not create_destination:
                raise DirectoryAccessError(
                    "destination directory does not exist; explicit creation is required"
                )
            destination_creation = self._directory_manager.create_destination(
                destination_validation.path,
                dry_run=dry_run,
            )
            destination_root = destination_creation.path
        else:
            destination_root = destination_validation.path

        results = tuple(
            self._execute_one(
                action,
                source_root=source_root,
                destination_root=destination_root,
                dry_run=dry_run,
                overwrite_existing=overwrite_existing,
            )
            for action in actions
        )
        return ExecutionResult(
            results=results,
            dry_run=dry_run,
            destination_creation=destination_creation,
        )

    def _execute_one(
        self,
        action: SyncAction,
        *,
        source_root: Path,
        destination_root: Path,
        dry_run: bool,
        overwrite_existing: bool = False,
    ) -> ActionExecution:
        try:
            target = self._target_path(destination_root, action.target_relative_path)
            if isinstance(action, RemoveHistoricalVersion):
                return ActionExecution(
                    action,
                    ExecutionStatus.DRY_RUN if dry_run else ExecutionStatus.EXECUTED,
                    "history-only action; no file-system change",
                )
            if isinstance(action, DeleteTarget):
                return self._delete(action, target, dry_run=dry_run)

            source_relative_path = (
                action.fallback_source
                if isinstance(action, FallbackTarget)
                else action.source_relative_path
            )
            source = self._source_file(source_root, source_relative_path)
            if dry_run:
                return ActionExecution(
                    action,
                    ExecutionStatus.DRY_RUN,
                    f"would write {target}",
                )

            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(action, CreateTarget) and target.exists():
                if self._target_matches_action(action, source, target):
                    return ActionExecution(
                        action,
                        ExecutionStatus.SKIPPED,
                        "target already contains the planned content",
                    )
                if not overwrite_existing:
                    return ActionExecution(
                        action,
                        ExecutionStatus.FAILED,
                        "create refused because target already exists with different content",
                    )
                if not target.is_file():
                    return ActionExecution(
                        action,
                        ExecutionStatus.FAILED,
                        "create refused because existing target is not a regular file",
                    )
                self._write_target(action, source, target)
                return ActionExecution(action, ExecutionStatus.EXECUTED, f"overwrote {target}")

            self._write_target(action, source, target)
            return ActionExecution(action, ExecutionStatus.EXECUTED, f"wrote {target}")
        except (OSError, DirectoryAccessError, PathPolicyError, ValueError) as error:
            return ActionExecution(action, ExecutionStatus.FAILED, str(error))

    @staticmethod
    def _source_file(source_root: Path, relative_path: str) -> Path:
        if not is_safe_relative_path(relative_path):
            raise PathPolicyError(f"unsafe source relative path: {relative_path!r}")
        candidate = source_root / relative_path
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as error:
            raise DirectoryAccessError(f"source file does not exist: {candidate}") from error
        if not resolved.is_relative_to(source_root):
            raise PathPolicyError(f"source file escapes task root: {relative_path!r}")
        if not resolved.is_file():
            raise DirectoryAccessError(f"source is not a file: {candidate}")
        return resolved

    @staticmethod
    def _target_path(destination_root: Path, relative_path: str) -> Path:
        if not is_safe_relative_path(relative_path):
            raise PathPolicyError(f"unsafe target relative path: {relative_path!r}")
        candidate = destination_root / relative_path
        current = destination_root
        for part in Path(relative_path).parts:
            current /= part
            if current.is_symlink():
                raise PathPolicyError(f"target path contains a symbolic link: {relative_path!r}")
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as error:
            raise PathPolicyError(f"cannot resolve target path: {candidate}") from error
        if not resolved.is_relative_to(destination_root):
            raise PathPolicyError(f"target escapes task root: {relative_path!r}")
        return resolved

    def _target_matches_action(
        self,
        action: CreateTarget,
        source: Path,
        target: Path,
    ) -> bool:
        if not target.is_file():
            return False
        if action.output_kind is OutputKind.STRM:
            try:
                return target.read_text(encoding="utf-8") == action.rendered_content
            except (OSError, UnicodeError):
                return False
        try:
            return filecmp.cmp(source, target, shallow=False)
        except OSError:
            return False

    def _write_target(
        self,
        action: CreateTarget | UpdateTarget | FallbackTarget,
        source: Path,
        target: Path,
    ) -> None:
        if action.output_kind is OutputKind.STRM:
            if action.rendered_content is None:
                raise ValueError("STRM action has no rendered content")
            self._atomic_write_text(target, action.rendered_content)
        else:
            self._atomic_copy(source, target)

    @staticmethod
    def _atomic_write_text(target: Path, content: str) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.chmod(0o644)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _atomic_copy(source: Path, target: Path) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _delete(
        action: DeleteTarget,
        target: Path,
        *,
        dry_run: bool,
    ) -> ActionExecution:
        if not target.exists():
            return ActionExecution(
                action,
                ExecutionStatus.SKIPPED,
                "managed target is already absent",
            )
        if not target.is_file():
            return ActionExecution(
                action,
                ExecutionStatus.FAILED,
                "managed target is not a regular file",
            )
        if dry_run:
            return ActionExecution(action, ExecutionStatus.DRY_RUN, f"would delete {target}")
        target.unlink()
        return ActionExecution(action, ExecutionStatus.EXECUTED, f"deleted {target}")
