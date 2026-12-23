"""Read-only inspection and companion file helpers for destination targets."""

import filecmp
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path, PurePosixPath

from strmsync.domain import CreateTarget, DeleteTarget, OutputKind, SyncAction
from strmsync.domain.exceptions import ConfigurationError
from strmsync.domain.validation import is_safe_relative_path

DEFAULT_COMPANION_SUFFIXES: tuple[str, ...] = (".nfo", "-thumb.jpg")


class ExistingTargetState(StrEnum):
    """Disk state of a destination path targeted by a CreateTarget action."""

    ABSENT = "absent"
    IDENTICAL = "identical"
    DIFFERENT = "different"


def normalize_companion_suffixes(raw_suffixes: Sequence[str]) -> tuple[str, ...]:
    """Validate and deduplicate companion file suffixes attached to deleted STRM stems."""
    normalized: list[str] = []
    seen: set[str] = set()
    errors: list[str] = []
    for raw in raw_suffixes:
        suffix = raw.strip()
        if not suffix:
            continue
        if (
            "/" in suffix
            or "\\" in suffix
            or "\x00" in suffix
            or ".." in suffix
            or suffix in {".", "-"}
        ):
            errors.append(f"伴随文件后缀无效（不能包含路径分隔符或 ..）：{suffix!r}")
            continue
        if suffix.lower() == ".strm":
            errors.append("伴随文件后缀不能包含 .strm。")
            continue
        key = suffix.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(suffix)
    if errors:
        raise ConfigurationError(tuple(errors))
    return tuple(normalized)


def companion_relative_paths(
    strm_relative_path: str,
    suffixes: tuple[str, ...],
) -> tuple[str, ...]:
    """Compute exact sibling companion paths sharing the deleted STRM file's stem."""
    if not suffixes or not is_safe_relative_path(strm_relative_path):
        return ()
    target = PurePosixPath(strm_relative_path)
    stem = target.stem
    if not stem:
        return ()
    parent = target.parent
    results: list[str] = []
    for suffix in suffixes:
        filename = f"{stem}{suffix}"
        rel = filename if parent == PurePosixPath(".") else (parent / filename).as_posix()
        if rel != strm_relative_path and is_safe_relative_path(rel):
            results.append(rel)
    return tuple(results)


def find_existing_companion_deletions(
    destination_root: Path,
    actions: tuple[SyncAction, ...],
    suffixes: tuple[str, ...],
    *,
    protected_targets: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """Find regular companion files on disk that will be removed with DeleteTarget STRM actions."""
    if not suffixes or not destination_root.is_dir():
        return ()
    resolved_destination = destination_root.resolve()
    found: list[str] = []
    seen: set[str] = set()
    for action in actions:
        if not isinstance(action, DeleteTarget) or action.output_kind is not OutputKind.STRM:
            continue
        for rel in companion_relative_paths(action.target_relative_path, suffixes):
            if rel in seen or rel in protected_targets:
                continue
            candidate = destination_root / rel
            current = destination_root
            has_symlink = False
            for part in Path(rel).parts:
                current /= part
                if current.is_symlink():
                    has_symlink = True
                    break
            if has_symlink or not candidate.exists():
                continue
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            if not resolved.is_relative_to(resolved_destination) or not resolved.is_file():
                continue
            seen.add(rel)
            found.append(rel)
    return tuple(found)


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
