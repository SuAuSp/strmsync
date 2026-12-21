"""Application-layer test factories."""

from pathlib import Path

from strmsync.application import DirectoryService, TaskDraft
from strmsync.domain import (
    CurrentSnapshot,
    NamingRule,
    OutputKind,
    PathMapping,
    SourceFile,
    TaskConfig,
)
from strmsync.infrastructure.filesystem import AllowedRoots, PathPolicy


def make_draft(
    source: Path,
    destination: Path,
    *,
    task_key: str = "show-a",
    allow_create: bool = False,
) -> TaskDraft:
    return TaskDraft(
        TaskConfig(
            task_key=task_key,
            source_root=str(source),
            destination_root=str(destination),
            rules=(
                NamingRule(
                    rule_key="video",
                    source_pattern=r"Show \[(\d{2})\].*\.mp4$",
                    output_kind=OutputKind.STRM,
                    target_suffix=".strm",
                    destination_template="S01E%02d",
                ),
            ),
            path_mappings=(PathMapping(str(source.parent), "/videos"),),
        ),
        create_destination_if_missing=allow_create,
    )


def make_directory_service(source: Path, destination_root: Path) -> DirectoryService:
    return DirectoryService(PathPolicy(AllowedRoots((source,), (destination_root,))))


def one_episode_snapshot() -> CurrentSnapshot:
    return CurrentSnapshot((SourceFile("Show [01].mp4", 10, 100, "10:100"),))
