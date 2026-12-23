"""Presentation-oriented grouping adapter for the flat planner contract."""

from dataclasses import dataclass, field

from strmsync.application.models import TaskDraft
from strmsync.domain import NamingRule, OutputKind, PathMapping, TaskConfig
from strmsync.domain.exceptions import ConfigurationError
from strmsync.domain.validation import validate_task


@dataclass(frozen=True, slots=True)
class FileRuleDraft:
    rule_key: str
    source_pattern: str
    output_kind: OutputKind
    target_suffix: str
    episode_offset: int = 0


@dataclass(frozen=True, slots=True)
class RuleVersionDraft:
    version_key: str
    destination_template: str
    priority: int
    rules: tuple[FileRuleDraft, ...]


@dataclass(frozen=True, slots=True)
class VersionedTaskDraft:
    task_key: str
    source_root: str
    destination_root: str
    versions: tuple[RuleVersionDraft, ...]
    path_mappings: tuple[PathMapping, ...] = field(default_factory=tuple)
    first_episode: int = 1
    last_episode: int | None = None
    create_destination_if_missing: bool = False
    overwrite_existing: bool = False
    companion_cleanup_suffixes: tuple[str, ...] = ()


def flatten_versioned_config(draft: VersionedTaskDraft) -> TaskDraft:
    """Expand shared version fields into the existing flat naming rules."""
    errors: list[str] = []
    if not draft.versions:
        errors.append("at least one rule version is required")
    version_keys = [version.version_key for version in draft.versions]
    if any(not key.strip() for key in version_keys):
        errors.append("version_key must not be empty")
    if len(version_keys) != len(set(version_keys)):
        errors.append("version_key values must be unique")

    flat_rules: list[NamingRule] = []
    for version in draft.versions:
        if not version.rules:
            errors.append(f"version {version.version_key!r} must contain at least one rule")
        for rule in version.rules:
            flat_rules.append(
                NamingRule(
                    rule_key=rule.rule_key,
                    source_pattern=rule.source_pattern,
                    output_kind=rule.output_kind,
                    target_suffix=rule.target_suffix,
                    destination_template=version.destination_template,
                    episode_offset=rule.episode_offset,
                    priority=version.priority,
                    version_key=version.version_key,
                )
            )
    if errors:
        raise ConfigurationError(tuple(errors))

    task = TaskConfig(
        task_key=draft.task_key,
        source_root=draft.source_root,
        destination_root=draft.destination_root,
        rules=tuple(flat_rules),
        path_mappings=draft.path_mappings,
        first_episode=draft.first_episode,
        last_episode=draft.last_episode,
    )
    validate_task(task)
    return TaskDraft(
        task,
        create_destination_if_missing=draft.create_destination_if_missing,
        overwrite_existing=draft.overwrite_existing,
        companion_cleanup_suffixes=draft.companion_cleanup_suffixes,
    )


def expand_flat_config(draft: TaskDraft) -> VersionedTaskDraft:
    """Restore UI grouping, treating every legacy rule as its own version."""
    validate_task(draft.config)
    groups: dict[str, list[NamingRule]] = {}
    for rule in draft.config.rules:
        version_key = rule.version_key or f"legacy:{rule.rule_key}"
        groups.setdefault(version_key, []).append(rule)

    versions = tuple(
        RuleVersionDraft(
            version_key=version_key,
            destination_template=rules[0].destination_template,
            priority=rules[0].priority,
            rules=tuple(
                FileRuleDraft(
                    rule_key=rule.rule_key,
                    source_pattern=rule.source_pattern,
                    output_kind=rule.output_kind,
                    target_suffix=rule.target_suffix,
                    episode_offset=rule.episode_offset,
                )
                for rule in rules
            ),
        )
        for version_key, rules in groups.items()
    )
    config = draft.config
    return VersionedTaskDraft(
        task_key=config.task_key,
        source_root=config.source_root,
        destination_root=config.destination_root,
        versions=versions,
        path_mappings=config.path_mappings,
        first_episode=config.first_episode,
        last_episode=config.last_episode,
        create_destination_if_missing=draft.create_destination_if_missing,
        overwrite_existing=draft.overwrite_existing,
        companion_cleanup_suffixes=draft.companion_cleanup_suffixes,
    )
