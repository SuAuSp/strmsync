"""Read-only inspection for preexisting destination files before execution."""

import filecmp
from pathlib import Path

from strmsync.domain import CreateTarget, OutputKind, SyncAction
from strmsync.domain.validation import is_safe_relative_path


def count_existing_different_targets(
    source_root: Path,
    destination_root: Path,
    actions: tuple[SyncAction, ...],
) -> int:
    """Count CreateTarget actions whose destination file already exists with different content."""
    if not destination_root.is_dir():
        return 0
    resolved_destination = destination_root.resolve()
    count = 0
    for action in actions:
        if not isinstance(action, CreateTarget):
            continue
        if not is_safe_relative_path(action.target_relative_path):
            continue
        candidate = destination_root / action.target_relative_path
        if candidate.is_symlink() or not candidate.exists():
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(resolved_destination):
            continue
        if not resolved.is_file():
            count += 1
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
        if not matches:
            count += 1
    return count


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
