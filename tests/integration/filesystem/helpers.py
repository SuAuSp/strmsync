"""Temporary task and executor factories."""

from pathlib import Path

from strmsync.domain import NamingRule, OutputKind, PathMapping, TaskConfig
from strmsync.infrastructure.filesystem import AllowedRoots, FileSystemExecutor, PathPolicy


def make_task(source: Path, destination: Path, *, output_kind: OutputKind) -> TaskConfig:
    suffix = ".strm" if output_kind is OutputKind.STRM else ".ass"
    extension = "mp4" if output_kind is OutputKind.STRM else "ass"
    return TaskConfig(
        task_key="temporary-test-task",
        source_root=str(source),
        destination_root=str(destination),
        rules=(
            NamingRule(
                rule_key="media",
                source_pattern=rf"Show \[(\d{{2}})\].*\.{extension}$",
                output_kind=output_kind,
                target_suffix=suffix,
                destination_template="S01E%02d",
            ),
        ),
        path_mappings=(PathMapping(str(source.parent), "/videos"),),
    )


def make_executor(source: Path, destination_root: Path) -> FileSystemExecutor:
    policy = PathPolicy(AllowedRoots((source,), (destination_root,)))
    return FileSystemExecutor(policy)

