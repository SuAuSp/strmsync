"""Immutable input and state models used by the synchronization planner."""

from dataclasses import dataclass, field
from enum import StrEnum


class OutputKind(StrEnum):
    """How a source should be represented in the media library."""

    STRM = "strm"
    COPY = "copy"


@dataclass(frozen=True, slots=True)
class PathMapping:
    """Map a host-visible absolute path to a media-server-visible path."""

    source_prefix: str
    media_prefix: str


@dataclass(frozen=True, slots=True)
class NamingRule:
    """Describe how a source filename maps to an episode target."""

    rule_key: str
    source_pattern: str
    output_kind: OutputKind
    target_suffix: str
    destination_template: str
    episode_offset: int = 0
    priority: int = 0
    version_key: str = ""


@dataclass(frozen=True, slots=True)
class TaskConfig:
    """All planner-relevant configuration for one synchronization task."""

    task_key: str
    source_root: str
    destination_root: str
    rules: tuple[NamingRule, ...]
    path_mappings: tuple[PathMapping, ...] = field(default_factory=tuple)
    first_episode: int = 1
    last_episode: int | None = None


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A file observed by a scanner, expressed relative to ``source_root``."""

    relative_path: str
    size: int | None = None
    modified_ns: int | None = None
    fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class CurrentSnapshot:
    """All source files visible during one scan."""

    files: tuple[SourceFile, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class SourceVersion:
    """A source version associated with a managed target."""

    source_relative_path: str
    fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class ManagedTarget:
    """The persisted version history for one generated target."""

    target_relative_path: str
    episode: int
    rule_key: str
    output_kind: OutputKind
    versions: tuple[SourceVersion, ...]
    active_source: str
    rendered_content: str | None = None


@dataclass(frozen=True, slots=True)
class PreviousState:
    """State recorded after the previous successful synchronization."""

    targets: tuple[ManagedTarget, ...] = field(default_factory=tuple)
