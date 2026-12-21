"""CLI behavior using temporary source and destination roots only."""

from pathlib import Path

from sqlalchemy import select

from strmsync.cli import main
from strmsync.infrastructure.database import (
    StateRepository,
    SyncRunStatus,
    TaskRepository,
    create_session_factory,
    create_sqlite_engine,
    session_scope,
)
from strmsync.infrastructure.database.models import SyncRunRow


def _write_config(
    path: Path,
    source: Path,
    destination: Path,
    allowed_destination: Path,
    *,
    allow_create: bool,
) -> None:
    path.write_text(
        f"""\
task_key: cli-test
source_root: {source}
destination_root: {destination}
allowed_source_roots:
  - {source}
allowed_destination_roots:
  - {allowed_destination}
create_destination_if_missing: {str(allow_create).lower()}
path_mappings:
  - source_prefix: {source.parent}
    media_prefix: /videos
rules:
  - rule_key: video
    source_pattern: 'Show \\[(\\d{{2}})\\].*\\.mp4$'
    output_kind: strm
    target_suffix: .strm
    destination_template: S01E%02d
""",
        encoding="utf-8",
    )


def test_cli_defaults_to_dry_run(tmp_path: Path, capsys: object) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    _write_config(config, source, destination, destination, allow_create=False)

    exit_code = main(["scan", str(config)])

    assert exit_code == 0
    assert tuple(destination.iterdir()) == ()
    # capsys is requested so pytest captures and isolates command output.
    assert capsys is not None


def test_cli_apply_writes_target_and_state(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    state = tmp_path / "state.json"
    _write_config(config, source, destination, destination, allow_create=False)

    exit_code = main(["scan", str(config), "--apply", "--state", str(state)])

    assert exit_code == 0
    assert (destination / "S01E01.strm").is_file()
    assert state.is_file()


def test_cli_requires_both_config_and_flag_to_create_destination(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "emby"
    destination = allowed_destination / "Show" / "S01"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    _write_config(config, source, destination, allowed_destination, allow_create=True)

    refused = main(["scan", str(config), "--apply"])
    accepted = main(
        ["scan", str(config), "--apply", "--create-destination"]
    )

    assert refused == 1
    assert accepted == 0
    assert (destination / "S01E01.strm").is_file()


def test_cli_flag_cannot_override_disabled_directory_creation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "emby"
    destination = allowed_destination / "Show" / "S01"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    _write_config(config, source, destination, allowed_destination, allow_create=False)

    exit_code = main(
        ["scan", str(config), "--apply", "--create-destination"]
    )

    assert exit_code == 1
    assert not destination.exists()


def test_cli_database_persists_task_state_and_runs(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    database = tmp_path / "strmsync.sqlite3"
    _write_config(config, source, destination, destination, allow_create=False)

    first = main(["scan", str(config), "--apply", "--database", str(database)])
    (source / "Show [01] v2.mp4").write_bytes(b"new-version")
    second = main(["scan", str(config), "--database", str(database)])

    engine = create_sqlite_engine(database)
    factory = create_session_factory(engine)
    try:
        with session_scope(factory) as session:
            task = TaskRepository(session).get_by_key("cli-test")
            assert task is not None
            state = StateRepository(session).get_previous_state(task.id)
            runs = tuple(session.scalars(select(SyncRunRow).order_by(SyncRunRow.id)))
    finally:
        engine.dispose()

    assert first == 0
    assert second == 0
    assert len(state.targets) == 1
    assert len(state.targets[0].versions) == 1
    assert [run.status for run in runs] == [
        SyncRunStatus.SUCCEEDED.value,
        SyncRunStatus.DRY_RUN.value,
    ]


def test_cli_database_records_executor_setup_failure(tmp_path: Path) -> None:
    source = tmp_path / "source"
    allowed_destination = tmp_path / "destination-root"
    destination = allowed_destination / "missing"
    source.mkdir()
    allowed_destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    database = tmp_path / "strmsync.sqlite3"
    _write_config(config, source, destination, allowed_destination, allow_create=True)

    exit_code = main(["scan", str(config), "--apply", "--database", str(database)])

    engine = create_sqlite_engine(database)
    factory = create_session_factory(engine)
    try:
        with session_scope(factory) as session:
            run = session.scalar(select(SyncRunRow))
            assert run is not None
            assert run.status == SyncRunStatus.FAILED.value
            assert run.error is not None
            task = TaskRepository(session).get_by_key("cli-test")
            assert task is not None
            assert StateRepository(session).get_previous_state(task.id).targets == ()
    finally:
        engine.dispose()

    assert exit_code == 1
    assert not destination.exists()


def test_cli_task_import_and_list(tmp_path: Path, capsys: object) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    config = tmp_path / "task.yaml"
    database = tmp_path / "strmsync.sqlite3"
    _write_config(config, source, destination, destination, allow_create=False)

    imported = main(["task", "import", str(config), "--database", str(database)])
    listed = main(["task", "list", "--database", str(database)])

    assert imported == 0
    assert listed == 0
    assert capsys is not None


def test_application_cli_runs_persisted_task_and_delete_keeps_media(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "Show [01].mp4").write_bytes(b"video")
    config = tmp_path / "task.yaml"
    database = tmp_path / "strmsync.sqlite3"
    settings = tmp_path / "settings.yaml"
    _write_config(config, source, destination, destination, allow_create=False)
    settings.write_text(
        f"""\
database_path: {database}
allowed_source_roots:
  - {source}
allowed_destination_roots:
  - {destination}
""",
        encoding="utf-8",
    )

    assert main(["task", "import", str(config), "--database", str(database)]) == 0
    assert main(["sync", "preview", "cli-test", "--settings", str(settings)]) == 0
    assert tuple(destination.iterdir()) == ()
    assert main(["sync", "run", "cli-test", "--settings", str(settings)]) == 0
    target = destination / "S01E01.strm"
    assert target.is_file()
    assert main(["sync", "history", "cli-test", "--settings", str(settings)]) == 0
    assert main(["task", "show", "cli-test", "--database", str(database)]) == 0

    assert main(["task", "delete", "cli-test", "--database", str(database)]) == 0
    assert target.is_file()
    assert main(["sync", "preview", "cli-test", "--settings", str(settings)]) == 1
