"""Read-only inspection for preexisting destination files before execution."""

import filecmp
from enum import StrEnum
from pathlib import Path

from strmsync.domain import CreateTarget, OutputKind, SyncAction
from strmsync.domain.validation import is_safe_relative_path


class ExistingTargetState(StrEnum):
    """Disk state of a destination path targeted by a CreateTarget action."""

    ABSENT = "absent"
    IDENTICAL = "identical"
    DIFFERENT = "different"


def inspect_create_targets(
    source_root: Path,
    destination_root: Path,
    actions: tuple[SyncAction, ...],
) -> dict[str, ExistingTargetState]:
    """Classify each CreateTarget action against existing files in destination_root."""
    create_actions = [action for action in actions if isinstance(action, CreateTarget)]
    if not create_actions:
        return {}
    if not destination_root.is_dir():
        return {
            action.target_relative_path: ExistingTargetState.ABSENT
            for action in create_actions
        }
    resolved_destination = destination_root.resolve()
    states: dict[str, ExistingTargetState] = {}
    for action in create_actions:
        rel_path = action.target_relative_path
        if not is_safe_relative_path(rel_path):
            states[rel_path] = ExistingTargetState.ABSENT
            continue
        candidate = destination_root / rel_path
        if candidate.is_symlink() or not candidate.exists():
            states[rel_path] = ExistingTargetState.ABSENT
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            states[rel_path] = ExistingTargetState.ABSENT
            continue
        if not resolved.is_relative_to(resolved_destination):
            states[rel_path] = ExistingTargetState.ABSENT
            continue
        if not resolved.is_file():
            states[rel_path] = ExistingTargetState.DIFFERENT
            continue
        if action.output_kind is OutputKind.STRM:
            try:
                matches = resolved.read_text(encoding="utf-8") == action.rendered_content
            except (OSError, UnicodeError):
                matches = False
        else:
            source = source_root / action.source_relative_path
            try:
                matches = source.is_file() and filecmp.cmp(source, resolved, shallow=False)
            except OSError:
                matches = False
        states[rel_path] = (
            ExistingTargetState.IDENTICAL if matches else ExistingTargetState.DIFFERENT
        )
    return states


def count_existing_different_targets(
    source_root: Path,
    destination_root: Path,
    actions: tuple[SyncAction, ...],
) -> int:
    """Count CreateTarget actions whose destination file already exists with different content."""
    states = inspect_create_targets(source_root, destination_root, actions)
    return sum(1 for state in states.values() if state is ExistingTargetState.DIFFERENT)


def existing_target_warning(count: int, *, overwrite_existing: bool) -> str | None:
    """Build a user-facing preview warning when preexisting different targets are found."""
    if count <= 0:
        return None
    if overwrite_existing:
        return (
            f"目标目录已存在 {count} 个内容不同的同名文件，"
            "已启用覆盖更新，扫描时将原子替换并纳入管理。"
        )
    return (
        f"目标目录已存在 {count} 个内容不同的同名文件；当前禁止覆盖，直接扫描会失败。"
        "如需更新旧文件，请在「3. 路径与安全」勾选「允许覆盖已存在的同名文件」。"
    )
