"""Application composition tests using only temporary resources."""

from pathlib import Path

from strmsync.application import SyncRunStatus, TaskDraft
from strmsync.bootstrap import create_runtime
from strmsync.domain import NamingRule, OutputKind, PathMapping, TaskConfig
from strmsync.infrastructure.config import AppSettings
from strmsync.infrastructure.filesystem import AllowedRoots


def _settings(tmp_path: Path, source: Path, destination: Path) -> AppSettings:
    return AppSettings(
        tmp_path / "strmsync.sqlite3",
        AllowedRoots((source,), (destination,)),
    )


def _draft(source: Path, destination: Path) -> TaskDraft:
    return TaskDraft(
        TaskConfig(
            task_key="integrated-show",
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
        )
    )


def test_runtime_create_preview_execute_and_restart(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    settings = _settings(tmp_path, source, destination)

    runtime = create_runtime(settings)
    try:
        task = runtime.tasks.create_task(
            _draft(source, destination), confirmed=True
        )
        preview = runtime.sync.preview(task.id)
        assert preview.plan.summary.create_count == 1
        assert tuple(destination.iterdir()) == ()

        outcome = runtime.sync.scan_once(task.id)
        assert outcome.status is SyncRunStatus.SUCCEEDED
        assert (destination / "S01E01.strm").is_file()
    finally:
        runtime.close()

    restarted = create_runtime(settings)
    try:
        task = restarted.tasks.get_task_by_key("integrated-show")
        preview = restarted.sync.preview(task.id)
        history = restarted.sync.get_history(task.id)
        assert preview.plan.summary.create_count == 0
        assert history[0].status is SyncRunStatus.SUCCEEDED
    finally:
        restarted.close()
