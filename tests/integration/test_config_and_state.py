"""YAML configuration and temporary JSON state adapter tests."""

from pathlib import Path

import pytest

from strmsync.domain import ManagedTarget, OutputKind, PreviousState, SourceVersion
from strmsync.infrastructure.config import (
    ConfigurationFileError,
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
