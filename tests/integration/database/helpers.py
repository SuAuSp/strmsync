"""Domain factories for database integration tests."""

from strmsync.domain import NamingRule, OutputKind, PathMapping, TaskConfig


def make_task(*, task_key: str = "show-a", priority: int = 10) -> TaskConfig:
    return TaskConfig(
        task_key=task_key,
        source_root=f"/temporary/source/{task_key}",
        destination_root=f"/temporary/destination/{task_key}",
        rules=(
            NamingRule(
                rule_key="video",
                source_pattern=r"Show \[(\d{2})\].*\.mp4$",
                output_kind=OutputKind.STRM,
                target_suffix=".strm",
                destination_template="S01E%02d",
                priority=priority,
            ),
        ),
        path_mappings=(PathMapping("/temporary/source", "/videos"),),
        first_episode=1,
        last_episode=12,
    )
