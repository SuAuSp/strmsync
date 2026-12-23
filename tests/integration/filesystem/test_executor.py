"""STRM, copy, update, fallback, and deletion execution tests."""

from collections.abc import Callable
from pathlib import Path

import pytest

from strmsync.domain import (
    CreateTarget,
    CurrentSnapshot,
    DeleteReason,
    DeleteTarget,
    FallbackTarget,
    OutputKind,
    PreviousState,
    SourceFile,
    UpdateReason,
    UpdateTarget,
    build_plan,
)
from strmsync.infrastructure.filesystem import ExecutionStatus
from tests.integration.filesystem.helpers import make_executor, make_task


def test_create_strm_writes_planned_content(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    plan = build_plan(
        task,
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [01].mp4"),)),
    )

    result = make_executor(source, destination).execute(task, plan.actions, dry_run=False)

    assert result.succeeded
    assert result.results[0].status is ExecutionStatus.EXECUTED
    assert (destination / "S01E01.strm").read_text(encoding="utf-8") == (
        f"/videos/{source.name}/Show [01].mp4\n"
    )


def test_dry_run_does_not_create_target(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    plan = build_plan(
        task,
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [01].mp4"),)),
    )

    result = make_executor(source, destination).execute(task, plan.actions)

    assert result.results[0].status is ExecutionStatus.DRY_RUN
    assert tuple(destination.iterdir()) == ()


def test_create_refuses_different_existing_target(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    existing = destination / "S01E01.strm"
    existing.write_text("external content\n", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/source/Show [01].mp4\n",
    )

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert not result.succeeded
    assert existing.read_text(encoding="utf-8") == "external content\n"


def test_create_overwrites_different_existing_target_when_enabled(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    existing = destination / "S01E01.strm"
    existing.write_text("old-script-path\n", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/source/Show [01].mp4\n",
    )

    result = make_executor(source, destination).execute(
        task, (action,), dry_run=False, overwrite_existing=True
    )

    assert result.succeeded
    assert result.results[0].status is ExecutionStatus.EXECUTED
    assert existing.read_text(encoding="utf-8") == "/videos/source/Show [01].mp4\n"


def test_create_overwrite_still_refuses_directory_target(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    (destination / "S01E01.strm").mkdir()
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/source/Show [01].mp4\n",
    )

    result = make_executor(source, destination).execute(
        task, (action,), dry_run=False, overwrite_existing=True
    )

    assert not result.succeeded
    assert (destination / "S01E01.strm").is_dir()


def test_repeated_identical_create_is_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="/videos/source/Show [01].mp4\n",
    )
    target = destination / "S01E01.strm"
    target.write_text(action.rendered_content or "", encoding="utf-8")

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert result.results[0].status is ExecutionStatus.SKIPPED


def test_copy_action_atomically_copies_source(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    subtitle = source / "Show [01].ass"
    subtitle.write_text("subtitle", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.COPY)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.COPY,
        source_relative_path=subtitle.name,
        target_relative_path="S01E01.ass",
        rendered_content=None,
    )

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert result.succeeded
    assert (destination / "S01E01.ass").read_text(encoding="utf-8") == "subtitle"


def test_update_and_fallback_replace_target(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01] v1.mp4").write_bytes(b"v1")
    (source / "Show [01] v2.mp4").write_bytes(b"v2")
    target = destination / "S01E01.strm"
    target.write_text("old\n", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    update = UpdateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        previous_source="Show [01] v1.mp4",
        source_relative_path="Show [01] v2.mp4",
        target_relative_path=target.name,
        rendered_content="/videos/source/Show [01] v2.mp4\n",
        reason=UpdateReason.NEW_VERSION,
    )
    fallback = FallbackTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        removed_source="Show [01] v2.mp4",
        fallback_source="Show [01] v1.mp4",
        target_relative_path=target.name,
        rendered_content="/videos/source/Show [01] v1.mp4\n",
    )
    executor = make_executor(source, destination)

    assert executor.execute(task, (update,), dry_run=False).succeeded
    assert target.read_text(encoding="utf-8").endswith("v2.mp4\n")
    assert executor.execute(task, (fallback,), dry_run=False).succeeded
    assert target.read_text(encoding="utf-8").endswith("v1.mp4\n")


def test_delete_only_removes_named_managed_target(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    target = destination / "S01E01.strm"
    metadata = destination / "S01E01.nfo"
    target.write_text("pointer", encoding="utf-8")
    metadata.write_text("metadata", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = DeleteTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        removed_sources=("Show [01].mp4",),
        target_relative_path=target.name,
        reason=DeleteReason.LAST_SOURCE_REMOVED,
    )

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert result.succeeded
    assert not target.exists()
    assert metadata.exists()


def test_delete_strm_cleans_matching_companion_files_only(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    stem = "S01E25 - 简繁日内封★桜都字幕组"
    strm = destination / f"{stem}.strm"
    nfo = destination / f"{stem}.nfo"
    thumb = destination / f"{stem}-thumb.jpg"
    tvshow_nfo = destination / "tvshow.nfo"
    other_ep_nfo = destination / "S01E24 - 简繁日内封★桜都字幕组.nfo"
    for item in (strm, nfo, thumb, tvshow_nfo, other_ep_nfo):
        item.write_text("data", encoding="utf-8")

    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = DeleteTarget(
        episode=25,
        rule_key="media",
        output_kind=OutputKind.STRM,
        removed_sources=("Show [25].mp4",),
        target_relative_path=strm.name,
        reason=DeleteReason.LAST_SOURCE_REMOVED,
    )

    result = make_executor(source, destination).execute(
        task,
        (action,),
        dry_run=False,
        companion_cleanup_suffixes=(".nfo", "-thumb.jpg"),
    )

    assert result.succeeded
    assert not strm.exists()
    assert not nfo.exists()
    assert not thumb.exists()
    assert tvshow_nfo.exists()
    assert other_ep_nfo.exists()
    deleted_paths = {item.action.target_relative_path for item in result.results}
    assert deleted_paths == {strm.name, nfo.name, thumb.name}


def test_update_strm_preserves_companion_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01] v2.mp4").write_bytes(b"v2")
    strm = destination / "S01E01.strm"
    nfo = destination / "S01E01.nfo"
    thumb = destination / "S01E01-thumb.jpg"
    strm.write_text("old\n", encoding="utf-8")
    nfo.write_text("<episodedetails/>", encoding="utf-8")
    thumb.write_bytes(b"jpg")

    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = UpdateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        previous_source="Show [01] v1.mp4",
        source_relative_path="Show [01] v2.mp4",
        target_relative_path=strm.name,
        rendered_content="/videos/source/Show [01] v2.mp4\n",
        reason=UpdateReason.NEW_VERSION,
    )

    result = make_executor(source, destination).execute(
        task,
        (action,),
        dry_run=False,
        companion_cleanup_suffixes=(".nfo", "-thumb.jpg"),
    )

    assert result.succeeded
    assert nfo.exists()
    assert thumb.exists()


def test_executor_rejects_source_symlink_escape(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")
    make_symlink(source / "Show [01].mp4", outside)
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = CreateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="pointer\n",
    )

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert not result.succeeded
    assert not (destination / "S01E01.strm").exists()


def test_executor_refuses_target_symbolic_link(
    tmp_path: Path, make_symlink: Callable[[Path, Path], None]
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    real_target = destination / "real.strm"
    real_target.write_text("must stay unchanged\n", encoding="utf-8")
    make_symlink(destination / "S01E01.strm", real_target)
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = UpdateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        previous_source="old.mp4",
        source_relative_path="Show [01].mp4",
        target_relative_path="S01E01.strm",
        rendered_content="new\n",
        reason=UpdateReason.NEW_VERSION,
    )

    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert not result.succeeded
    assert real_target.read_text(encoding="utf-8") == "must stay unchanged\n"


def test_atomic_replace_failure_preserves_existing_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    target = destination / "S01E01.strm"
    target.write_text("old\n", encoding="utf-8")
    task = make_task(source, destination, output_kind=OutputKind.STRM)
    action = UpdateTarget(
        episode=1,
        rule_key="media",
        output_kind=OutputKind.STRM,
        previous_source="old.mp4",
        source_relative_path="Show [01].mp4",
        target_relative_path=target.name,
        rendered_content="new\n",
        reason=UpdateReason.NEW_VERSION,
    )

    def fail_replace(source_path: Path, target_path: Path) -> None:
        raise OSError(f"simulated replace failure: {source_path} -> {target_path}")

    monkeypatch.setattr("strmsync.infrastructure.filesystem.executor.os.replace", fail_replace)
    result = make_executor(source, destination).execute(task, (action,), dry_run=False)

    assert not result.succeeded
    assert target.read_text(encoding="utf-8") == "old\n"
    assert not tuple(destination.glob("*.tmp"))
