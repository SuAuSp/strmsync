"""Immutable output models produced by the synchronization planner."""

from dataclasses import dataclass, field
from enum import StrEnum

from strmsync.domain.models import OutputKind, PreviousState


class UpdateReason(StrEnum):
    """Why an existing target should be rewritten."""

    NEW_VERSION = "new_version"
    ACTIVE_SOURCE_REMOVED = "active_source_removed"
    SOURCE_CHANGED = "source_changed"
    CONTENT_CHANGED = "content_changed"


class DeleteReason(StrEnum):
    """Why a managed target should be removed."""

    LAST_SOURCE_REMOVED = "last_source_removed"
    NO_MATCHING_SOURCE = "no_matching_source"


class IgnoreReason(StrEnum):
    """Why a source does not produce a target action."""

    NO_RULE_MATCHED = "no_rule_matched"
    BELOW_EPISODE_RANGE = "below_episode_range"
    ABOVE_EPISODE_RANGE = "above_episode_range"
    INVALID_EPISODE = "invalid_episode"
    LOWER_PRIORITY = "lower_priority"
    UNCHANGED = "unchanged"


class ConflictReason(StrEnum):
    """Why the planner cannot safely select a target source."""

    MULTIPLE_RULES_SAME_TARGET = "multiple_rules_same_target"
    EXISTING_TARGET_RULE_MISMATCH = "existing_target_rule_mismatch"


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateTarget:
    episode: int
    rule_key: str
    output_kind: OutputKind
    source_relative_path: str
    target_relative_path: str
    rendered_content: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateTarget:
    episode: int
    rule_key: str
    output_kind: OutputKind
    previous_source: str
    source_relative_path: str
    target_relative_path: str
    rendered_content: str | None
    reason: UpdateReason


@dataclass(frozen=True, slots=True, kw_only=True)
class FallbackTarget:
    episode: int
    rule_key: str
    output_kind: OutputKind
    removed_source: str
    fallback_source: str
    target_relative_path: str
    rendered_content: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DeleteTarget:
    episode: int
    rule_key: str
    output_kind: OutputKind
    removed_sources: tuple[str, ...]
    target_relative_path: str
    reason: DeleteReason


@dataclass(frozen=True, slots=True, kw_only=True)
class RemoveHistoricalVersion:
    episode: int
    rule_key: str
    source_relative_path: str
    target_relative_path: str


type SyncAction = (
    CreateTarget | UpdateTarget | FallbackTarget | DeleteTarget | RemoveHistoricalVersion
)


@dataclass(frozen=True, slots=True, kw_only=True)
class IgnoredSource:
    relative_path: str
    reason: IgnoreReason
    rule_key: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanConflict:
    target_relative_path: str
    sources: tuple[str, ...]
    rule_keys: tuple[str, ...]
    reason: ConflictReason
    detail: str


@dataclass(frozen=True, slots=True)
class PlanSummary:
    create_count: int = 0
    update_count: int = 0
    fallback_count: int = 0
    delete_count: int = 0
    history_removal_count: int = 0
    ignored_count: int = 0
    conflict_count: int = 0


@dataclass(frozen=True, slots=True)
class SyncPlan:
    actions: tuple[SyncAction, ...] = field(default_factory=tuple)
    ignored: tuple[IgnoredSource, ...] = field(default_factory=tuple)
    conflicts: tuple[PlanConflict, ...] = field(default_factory=tuple)
    projected_state: PreviousState = field(default_factory=PreviousState)
    summary: PlanSummary = field(default_factory=PlanSummary)


def summarize(
    actions: tuple[SyncAction, ...],
    ignored: tuple[IgnoredSource, ...],
    conflicts: tuple[PlanConflict, ...],
) -> PlanSummary:
    """Build display-oriented counts from a completed plan."""
    return PlanSummary(
        create_count=sum(isinstance(action, CreateTarget) for action in actions),
        update_count=sum(isinstance(action, UpdateTarget) for action in actions),
        fallback_count=sum(isinstance(action, FallbackTarget) for action in actions),
        delete_count=sum(isinstance(action, DeleteTarget) for action in actions),
        history_removal_count=sum(
            isinstance(action, RemoveHistoricalVersion) for action in actions
        ),
        ignored_count=len(ignored),
        conflict_count=len(conflicts),
    )
