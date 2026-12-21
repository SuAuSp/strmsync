"""Optional JSON state files for stage-2 debugging and CLI demonstrations."""

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from strmsync.domain import ManagedTarget, OutputKind, PreviousState, SourceVersion
from strmsync.domain.validation import validate_previous_state


class StateFileError(ValueError):
    """Raised when a debug state file is malformed."""


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise StateFileError(f"{label} must be a mapping")
    return cast(Mapping[str, object], value)


def _string(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise StateFileError(f"{key} must be a string")
    return value


def load_state_file(path: Path) -> PreviousState:
    if not path.exists():
        return PreviousState()
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise StateFileError(f"cannot read state file {path}: {error}") from error
    data = _mapping(raw, "state")
    raw_targets = data.get("targets")
    if not isinstance(raw_targets, list):
        raise StateFileError("targets must be a list")

    targets: list[ManagedTarget] = []
    for target_index, raw_target in enumerate(raw_targets):
        item = _mapping(raw_target, f"targets[{target_index}]")
        raw_episode = item.get("episode")
        if isinstance(raw_episode, bool) or not isinstance(raw_episode, int):
            raise StateFileError("episode must be an integer")
        try:
            output_kind = OutputKind(_string(item, "output_kind"))
        except ValueError as error:
            raise StateFileError("output_kind must be 'strm' or 'copy'") from error
        raw_versions = item.get("versions")
        if not isinstance(raw_versions, list):
            raise StateFileError("versions must be a list")
        versions: list[SourceVersion] = []
        for version_index, raw_version in enumerate(raw_versions):
            version = _mapping(raw_version, f"versions[{version_index}]")
            fingerprint = version.get("fingerprint")
            if fingerprint is not None and not isinstance(fingerprint, str):
                raise StateFileError("fingerprint must be a string or null")
            versions.append(
                SourceVersion(
                    source_relative_path=_string(version, "source_relative_path"),
                    fingerprint=fingerprint,
                )
            )
        rendered_content = item.get("rendered_content")
        if rendered_content is not None and not isinstance(rendered_content, str):
            raise StateFileError("rendered_content must be a string or null")
        targets.append(
            ManagedTarget(
                target_relative_path=_string(item, "target_relative_path"),
                episode=raw_episode,
                rule_key=_string(item, "rule_key"),
                output_kind=output_kind,
                versions=tuple(versions),
                active_source=_string(item, "active_source"),
                rendered_content=rendered_content,
            )
        )

    state = PreviousState(tuple(targets))
    validate_previous_state(state)
    return state


def _state_data(state: PreviousState) -> dict[str, object]:
    return {
        "targets": [
            {
                "target_relative_path": target.target_relative_path,
                "episode": target.episode,
                "rule_key": target.rule_key,
                "output_kind": target.output_kind.value,
                "versions": [
                    {
                        "source_relative_path": version.source_relative_path,
                        "fingerprint": version.fingerprint,
                    }
                    for version in target.versions
                ],
                "active_source": target.active_source,
                "rendered_content": target.rendered_content,
            }
            for target in state.targets
        ]
    }


def save_state_file(path: Path, state: PreviousState) -> None:
    """Atomically save debug state after every file action has succeeded."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(_state_data(state), handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

