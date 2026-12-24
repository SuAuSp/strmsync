"""YAML configuration and temporary JSON state adapter tests."""

from pathlib import Path

import pytest

from strmsync.domain import ManagedTarget, OutputKind, PreviousState, SourceVersion
from strmsync.infrastructure.config import (
    ConfigurationFileError,
    load_app_settings,
    load_settings_file,
    load_task_file,
)
from strmsync.infrastructure.state_file import load_state_file, save_state_file


def _write_config(path: Path, source: Path, destination: Path, allowed_destination: Path) -> None:
    path.write_text(
        f"""\
task_key: test-show
source_root: {source}
destination_root: {destination}
allowed_source_roots:
  - {source}
allowed_destination_roots:
  - {allowed_destination}
create_destination_if_missing: true
first_episode: 1
last_episode: null
path_mappings:
  - source_prefix: {source.parent}
    media_prefix: /videos
rules:
  - rule_key: video
    source_pattern: 'Show \\[(\\d{{2}})\\].*\\.mp4$'
    output_kind: strm
    target_suffix: .strm
    destination_template: S01E%02d
    episode_offset: 0
    priority: 0
""",
        encoding="utf-8",
    )


def test_yaml_task_file_loads_typed_configuration(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination_root = tmp_path / "emby"
    destination = destination_root / "Show" / "S01"
    config = tmp_path / "task.yaml"
    source.mkdir()
    destination_root.mkdir()
    _write_config(config, source, destination, destination_root)

    loaded = load_task_file(config)

    assert loaded.task.task_key == "test-show"
    assert loaded.task.rules[0].output_kind is OutputKind.STRM
    assert loaded.create_destination_if_missing
    assert loaded.allowed_roots.destination_roots == (destination_root,)


def test_invalid_yaml_config_is_rejected(tmp_path: Path) -> None:
    config = tmp_path / "task.yaml"
    config.write_text("rules: []\n", encoding="utf-8")

    with pytest.raises(ConfigurationFileError):
        load_task_file(config)


def test_load_settings_resolves_relative_database_path(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    path = tmp_path / "settings.yaml"
    path.write_text(
        f"""\
database_path: data/strmsync.sqlite3
allowed_source_roots:
  - {source}
allowed_destination_roots:
  - {destination}
""",
        encoding="utf-8",
    )

    settings = load_settings_file(path)

    assert settings.database_path == tmp_path / "data" / "strmsync.sqlite3"
    assert settings.allowed_roots.source_roots == (source,)


def test_state_file_round_trip_is_lossless(tmp_path: Path) -> None:
    state = PreviousState(
        (
            ManagedTarget(
                target_relative_path="S01E01.strm",
                episode=1,
                rule_key="video",
                output_kind=OutputKind.STRM,
                versions=(SourceVersion("Show [01].mp4", "10:20"),),
                active_source="Show [01].mp4",
            ),
        )
    )
    path = tmp_path / "state" / "task.json"

    save_state_file(path, state)

    assert load_state_file(path) == state
    assert not tuple(path.parent.glob("*.tmp"))


def test_missing_state_file_means_empty_state(tmp_path: Path) -> None:
    assert load_state_file(tmp_path / "missing.json") == PreviousState()


def test_load_app_settings_from_environment_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src1 = tmp_path / "downloads1"
    src2 = tmp_path / "downloads2"
    dst = tmp_path / "library"
    db = tmp_path / "data" / "app.sqlite3"
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STRMSYNC_SETTINGS", raising=False)
    monkeypatch.setenv("STRMSYNC_DATABASE_PATH", str(db))
    monkeypatch.setenv("STRMSYNC_SOURCE_ROOTS", f"{src1}, {src2}")
    monkeypatch.setenv("STRMSYNC_DESTINATION_ROOTS", str(dst))
    monkeypatch.setenv("STRMSYNC_AUTH_ENABLED", "true")
    monkeypatch.setenv("STRMSYNC_AUTH_USERNAME", "rootadmin")
    monkeypatch.setenv("STRMSYNC_AUTH_COOKIE_SECURE", "true")

    settings = load_app_settings()

    assert settings.database_path == db
    assert settings.allowed_roots.source_roots == (src1, src2)
    assert settings.allowed_roots.destination_roots == (dst,)
    assert settings.auth is not None
    assert settings.auth.username == "rootadmin"
    assert settings.auth.cookie_secure is True


def test_load_app_settings_requires_both_roots_or_settings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    for var in (
        "STRMSYNC_SETTINGS",
        "STRMSYNC_DATABASE_PATH",
        "STRMSYNC_SOURCE_ROOTS",
        "STRMSYNC_DESTINATION_ROOTS",
    ):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ConfigurationFileError, match="no configuration found"):
        load_app_settings()

    monkeypatch.setenv("STRMSYNC_SOURCE_ROOTS", str(tmp_path / "downloads"))
    with pytest.raises(ConfigurationFileError, match="STRMSYNC_DESTINATION_ROOTS"):
        load_app_settings()


def test_load_settings_file_allows_env_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    override_source = tmp_path / "override_source"
    destination = tmp_path / "destination"
    override_db = tmp_path / "override.sqlite3"
    path = tmp_path / "settings.yaml"
    path.write_text(
        f"""\
database_path: data/strmsync.sqlite3
allowed_source_roots:
  - {source}
allowed_destination_roots:
  - {destination}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("STRMSYNC_DATABASE_PATH", str(override_db))
    monkeypatch.setenv("STRMSYNC_SOURCE_ROOTS", str(override_source))

    settings = load_settings_file(path)

    assert settings.database_path == override_db
    assert settings.allowed_roots.source_roots == (override_source,)
    assert settings.allowed_roots.destination_roots == (destination,)
