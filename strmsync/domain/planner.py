"""Deterministic, side-effect-free synchronization planning."""

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from strmsync.domain.actions import (
    ConflictReason,
    CreateTarget,
    DeleteReason,
    DeleteTarget,
    FallbackTarget,
    IgnoredSource,
    IgnoreReason,
    PlanConflict,
    RemoveHistoricalVersion,
    SyncAction,
    SyncPlan,
    UpdateReason,
    UpdateTarget,
    summarize,
)
from strmsync.domain.models import (
    CurrentSnapshot,
    ManagedTarget,
    NamingRule,
    OutputKind,
    PreviousState,
    SourceFile,
    SourceVersion,
    TaskConfig,
)
from strmsync.domain.validation import validate_planner_input


@dataclass(frozen=True, slots=True)
class _Candidate:
    source: SourceFile
    rule: NamingRule
    episode: int
    target_relative_path: str


def _normalize_drive_letter(value: str) -> str:
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        return value[0].upper() + value[1:]
    return value


def _path_has_prefix(path: str, prefix: str) -> bool:
    normalized_path = _normalize_drive_letter(path)
    normalized_prefix = _normalize_drive_letter(prefix.rstrip("/") or "/")
    if normalized_prefix == "/":
        return normalized_path.startswith("/")
    return normalized_path == normalized_prefix or normalized_path.startswith(
        normalized_prefix + "/"
    )


def _posix(value: str) -> str:
    """Normalize native separators so composed paths stay POSIX-stable."""
    return PurePosixPath(Path(value).as_posix()).as_posix()


def map_media_path(task: TaskConfig, source_relative_path: str) -> str:
    """Render a scanner-relative path as a media-server-visible absolute path."""
    source_path = str(PurePosixPath(_posix(task.source_root)) / source_relative_path)
    mappings = sorted(
        task.path_mappings,
        key=lambda mapping: (
            -len(_posix(mapping.source_prefix).rstrip("/")),
            mapping.source_prefix,
        ),
    )
    for mapping in mappings:
        source_prefix = _posix(mapping.source_prefix).rstrip("/") or "/"
        if not _path_has_prefix(source_path, source_prefix):
            continue
        suffix = source_path[len(source_prefix) :].lstrip("/")
        if not suffix:
            return _posix(mapping.media_prefix).rstrip("/") or "/"
        return str(PurePosixPath(_posix(mapping.media_prefix)) / suffix)
    return source_path


def _render_content(
    task: TaskConfig, rule: NamingRule, source_relative_path: str
) -> str | None:
    if rule.output_kind is OutputKind.STRM:
        return map_media_path(task, source_relative_path) + "\n"
    return None


def _candidate_sort_key(candidate: _Candidate) -> tuple[str, int, str, str]:
    return (
        candidate.target_relative_path,
        -candidate.rule.priority,
        candidate.rule.rule_key,
        candidate.source.relative_path,
    )


def _collect_candidates(
    task: TaskConfig, current: CurrentSnapshot
) -> tuple[dict[str, list[_Candidate]], list[IgnoredSource]]:
    grouped: dict[str, list[_Candidate]] = {}
    ignored: list[IgnoredSource] = []
    ordered_rules = sorted(task.rules, key=lambda rule: (-rule.priority, rule.rule_key))

    for source in sorted(current.files, key=lambda item: item.relative_path):
        matched_pattern = False
        accepted = False
        for rule in ordered_rules:
            match = re.match(rule.source_pattern, source.relative_path)
            if match is None:
                continue
            matched_pattern = True
            try:
                episode = int(match.group(1)) + rule.episode_offset
            except (TypeError, ValueError):
                ignored.append(
                    IgnoredSource(
                        relative_path=source.relative_path,
                        rule_key=rule.rule_key,
                        reason=IgnoreReason.INVALID_EPISODE,
                    )
                )
                continue

            if episode < task.first_episode:
                ignored.append(
                    IgnoredSource(
                        relative_path=source.relative_path,
                        rule_key=rule.rule_key,
                        reason=IgnoreReason.BELOW_EPISODE_RANGE,
                    )
                )
                continue
            if task.last_episode is not None and episode > task.last_episode:
                ignored.append(
                    IgnoredSource(
                        relative_path=source.relative_path,
                        rule_key=rule.rule_key,
                        reason=IgnoreReason.ABOVE_EPISODE_RANGE,
                    )
                )
                continue

            target = (rule.destination_template % episode) + rule.target_suffix
            candidate = _Candidate(
                source=source,
                rule=rule,
                episode=episode,
                target_relative_path=str(PurePosixPath(target)),
            )
            grouped.setdefault(candidate.target_relative_path, []).append(candidate)
            accepted = True

        if not matched_pattern:
            ignored.append(
                IgnoredSource(
                    relative_path=source.relative_path,
                    reason=IgnoreReason.NO_RULE_MATCHED,
                )
            )
        elif not accepted:
            # A range or parse-specific reason has already been recorded.
            continue

    for candidates in grouped.values():
        candidates.sort(key=_candidate_sort_key)
    return grouped, ignored


def _resolve_priorities(
    grouped: dict[str, list[_Candidate]],
) -> tuple[dict[str, tuple[_Candidate, ...]], list[IgnoredSource], list[PlanConflict]]:
    resolved: dict[str, tuple[_Candidate, ...]] = {}
    ignored: list[IgnoredSource] = []
    conflicts: list[PlanConflict] = []

    for target_path in sorted(grouped):
        candidates = grouped[target_path]
        highest_priority = max(candidate.rule.priority for candidate in candidates)
        winners = [
            candidate for candidate in candidates if candidate.rule.priority == highest_priority
        ]
        losers = [
            candidate for candidate in candidates if candidate.rule.priority != highest_priority
        ]

        for candidate in losers:
            ignored.append(
                IgnoredSource(
                    relative_path=candidate.source.relative_path,
                    rule_key=candidate.rule.rule_key,
                    reason=IgnoreReason.LOWER_PRIORITY,
                    detail=f"target {target_path!r} has a higher-priority candidate",
                )
            )

        winner_rule_keys = {candidate.rule.rule_key for candidate in winners}
        if len(winner_rule_keys) > 1:
            conflicts.append(
                PlanConflict(
                    target_relative_path=target_path,
                    sources=tuple(
                        sorted({candidate.source.relative_path for candidate in winners})
                    ),
                    rule_keys=tuple(sorted(winner_rule_keys)),
                    reason=ConflictReason.MULTIPLE_RULES_SAME_TARGET,
                    detail="multiple rules with equal priority produce the same target",
                )
            )
            continue

        winner_ref = winners[0]
        seen_paths: set[str] = set()
        deduped: list[_Candidate] = []
        # Keep the highest-priority match for each source file and include lower-priority
        # rules targeting the same path with identical output_kind and episode as fallbacks.
        for candidate in sorted(
            candidates,
            key=lambda item: (
                -item.rule.priority,
                item.rule.rule_key,
                item.source.relative_path,
            ),
        ):
            if (
                candidate.rule.output_kind is not winner_ref.rule.output_kind
                or candidate.episode != winner_ref.episode
            ):
                continue
            if candidate.source.relative_path in seen_paths:
                continue
            seen_paths.add(candidate.source.relative_path)
            deduped.append(candidate)

        resolved[target_path] = tuple(
            sorted(
                deduped,
                key=lambda candidate: (
                    candidate.rule.priority,
                    candidate.rule.rule_key,
                    candidate.source.relative_path,
                ),
            )
        )

    return resolved, ignored, conflicts


def _make_target(task: TaskConfig, candidates: tuple[_Candidate, ...]) -> ManagedTarget:
    active = candidates[-1]
    return ManagedTarget(
        target_relative_path=active.target_relative_path,
        episode=active.episode,
        rule_key=active.rule.rule_key,
        output_kind=active.rule.output_kind,
        versions=tuple(
            SourceVersion(
                source_relative_path=candidate.source.relative_path,
                fingerprint=candidate.source.fingerprint,
            )
            for candidate in candidates
        ),
        active_source=active.source.relative_path,
        rendered_content=_render_content(task, active.rule, active.source.relative_path),
    )


def _plan_existing_target(
    task: TaskConfig,
    previous: ManagedTarget,
    candidates: tuple[_Candidate, ...],
    current_paths: set[str],
) -> tuple[list[SyncAction], list[IgnoredSource], ManagedTarget | None]:
    if not candidates:
        delete_reason = (
            DeleteReason.NO_MATCHING_SOURCE
            if any(version.source_relative_path in current_paths for version in previous.versions)
            else DeleteReason.LAST_SOURCE_REMOVED
        )
        return (
            [
                DeleteTarget(
                    episode=previous.episode,
                    rule_key=previous.rule_key,
                    output_kind=previous.output_kind,
                    removed_sources=tuple(
                        version.source_relative_path for version in previous.versions
                    ),
                    target_relative_path=previous.target_relative_path,
                    reason=delete_reason,
                )
            ],
            [],
            None,
        )

    candidate_by_path = {
        candidate.source.relative_path: candidate for candidate in candidates
    }
    previous_by_path = {
        version.source_relative_path: version for version in previous.versions
    }
    previous_order = {
        version.source_relative_path: index for index, version in enumerate(previous.versions)
    }
    # Order versions by rule priority ascending; within the same priority keep existing
    # history order first and append newly discovered sources deterministically.
    version_paths = sorted(
        candidate_by_path,
        key=lambda path: (
            candidate_by_path[path].rule.priority,
            0 if path in previous_order else 1,
            previous_order.get(path, 0),
            path,
        ),
    )
    removed_paths = [
        version.source_relative_path
        for version in previous.versions
        if version.source_relative_path not in candidate_by_path
    ]

    if not version_paths:
        raise AssertionError("existing target planning requires at least one current candidate")

    versions = tuple(
        SourceVersion(
            source_relative_path=path,
            fingerprint=candidate_by_path[path].source.fingerprint,
        )
        for path in version_paths
    )
    active_source = version_paths[-1]
    rule = candidate_by_path[active_source].rule
    desired_content = _render_content(task, rule, active_source)
    projected = ManagedTarget(
        target_relative_path=previous.target_relative_path,
        episode=candidate_by_path[active_source].episode,
        rule_key=rule.rule_key,
        output_kind=rule.output_kind,
        versions=versions,
        active_source=active_source,
        rendered_content=desired_content,
    )

    actions: list[SyncAction] = []
    ignored: list[IgnoredSource] = []
    if active_source != previous.active_source:
        if previous.active_source in removed_paths and active_source in previous_by_path:
            actions.append(
                FallbackTarget(
                    episode=projected.episode,
                    rule_key=rule.rule_key,
                    output_kind=rule.output_kind,
                    removed_source=previous.active_source,
                    fallback_source=active_source,
                    target_relative_path=previous.target_relative_path,
                    rendered_content=desired_content,
                )
            )
        else:
            update_reason = (
                UpdateReason.ACTIVE_SOURCE_REMOVED
                if previous.active_source in removed_paths
                else UpdateReason.NEW_VERSION
            )
            actions.append(
                UpdateTarget(
                    episode=projected.episode,
                    rule_key=rule.rule_key,
                    output_kind=rule.output_kind,
                    previous_source=previous.active_source,
                    source_relative_path=active_source,
                    target_relative_path=previous.target_relative_path,
                    rendered_content=desired_content,
                    reason=update_reason,
                )
            )
    elif rule.output_kind is OutputKind.STRM:
        if previous.rendered_content != desired_content:
            actions.append(
                UpdateTarget(
                    episode=projected.episode,
                    rule_key=rule.rule_key,
                    output_kind=rule.output_kind,
                    previous_source=active_source,
                    source_relative_path=active_source,
                    target_relative_path=previous.target_relative_path,
                    rendered_content=desired_content,
                    reason=UpdateReason.CONTENT_CHANGED,
                )
            )
    elif rule.output_kind is OutputKind.COPY:
        old_fingerprint = previous_by_path[active_source].fingerprint
        new_fingerprint = candidate_by_path[active_source].source.fingerprint
        if old_fingerprint != new_fingerprint:
            actions.append(
                UpdateTarget(
                    episode=projected.episode,
                    rule_key=rule.rule_key,
                    output_kind=rule.output_kind,
                    previous_source=active_source,
                    source_relative_path=active_source,
                    target_relative_path=previous.target_relative_path,
                    rendered_content=None,
                    reason=UpdateReason.SOURCE_CHANGED,
                )
            )

    for path in removed_paths:
        if path == previous.active_source:
            continue
        actions.append(
            RemoveHistoricalVersion(
                episode=previous.episode,
                rule_key=previous.rule_key,
                source_relative_path=path,
                target_relative_path=previous.target_relative_path,
            )
        )

    has_target_action = any(
        isinstance(action, (UpdateTarget, FallbackTarget)) for action in actions
    )
    if not has_target_action:
        highest_priority = rule.priority
        ignored.extend(
            IgnoredSource(
                relative_path=candidate.source.relative_path,
                rule_key=candidate.rule.rule_key,
                reason=IgnoreReason.UNCHANGED,
            )
            for candidate in candidates
            if candidate.rule.priority == highest_priority
        )

    return actions, ignored, projected


_ACTION_ORDER: dict[type[object], int] = {
    CreateTarget: 0,
    UpdateTarget: 1,
    FallbackTarget: 2,
    DeleteTarget: 3,
    RemoveHistoricalVersion: 4,
}


def _action_sort_key(action: SyncAction) -> tuple[str, int, str]:
    source = getattr(
        action,
        "source_relative_path",
        getattr(action, "fallback_source", ""),
    )
    return (
        action.target_relative_path,
        _ACTION_ORDER[type(action)],
        str(source),
    )


def build_plan(
    task: TaskConfig,
    previous: PreviousState,
    current: CurrentSnapshot,
) -> SyncPlan:
    """Build an immutable synchronization plan without external side effects."""
    validate_planner_input(task, previous, current)
    grouped, ignored = _collect_candidates(task, current)
    resolved, priority_ignored, conflicts = _resolve_priorities(grouped)
    ignored.extend(priority_ignored)

    previous_by_target = {
        target.target_relative_path: target for target in previous.targets
    }
    conflicts_by_target = {
        conflict.target_relative_path: conflict for conflict in conflicts
    }
    current_paths = {source.relative_path for source in current.files}
    actions: list[SyncAction] = []
    projected_targets: dict[str, ManagedTarget] = {}

    all_target_paths = sorted(set(previous_by_target) | set(resolved))
    for target_path in all_target_paths:
        previous_target = previous_by_target.get(target_path)
        candidates = resolved.get(target_path, ())

        if target_path in conflicts_by_target:
            if previous_target is not None:
                projected_targets[target_path] = previous_target
            continue

        if previous_target is None:
            if not candidates:
                continue
            new_target = _make_target(task, candidates)
            projected_targets[target_path] = new_target
            actions.append(
                CreateTarget(
                    episode=new_target.episode,
                    rule_key=new_target.rule_key,
                    output_kind=new_target.output_kind,
                    source_relative_path=new_target.active_source,
                    target_relative_path=new_target.target_relative_path,
                    rendered_content=new_target.rendered_content,
                )
            )
            continue

        if candidates:
            selected = candidates[-1]
            rule_keys_in_task = {rule.rule_key for rule in task.rules}
            cross_rule_allowed = (
                previous_target.rule_key in rule_keys_in_task
                and selected.rule.output_kind is previous_target.output_kind
                and selected.episode == previous_target.episode
            )
            if (
                (selected.rule.rule_key != previous_target.rule_key and not cross_rule_allowed)
                or selected.rule.output_kind is not previous_target.output_kind
                or selected.episode != previous_target.episode
            ):
                conflict = PlanConflict(
                    target_relative_path=target_path,
                    sources=tuple(
                        sorted({candidate.source.relative_path for candidate in candidates})
                    ),
                    rule_keys=tuple(
                        sorted({previous_target.rule_key, selected.rule.rule_key})
                    ),
                    reason=ConflictReason.EXISTING_TARGET_RULE_MISMATCH,
                    detail="current candidates do not match the rule or episode of managed state",
                )
                conflicts.append(conflict)
                conflicts_by_target[target_path] = conflict
                projected_targets[target_path] = previous_target
                continue

        target_actions, target_ignored, projected_target = _plan_existing_target(
            task,
            previous_target,
            candidates,
            current_paths,
        )
        actions.extend(target_actions)
        ignored.extend(target_ignored)
        if projected_target is not None:
            projected_targets[target_path] = projected_target

    ordered_actions = tuple(sorted(actions, key=_action_sort_key))
    ordered_ignored = tuple(
        sorted(
            ignored,
            key=lambda item: (
                item.relative_path,
                item.rule_key or "",
                item.reason.value,
            ),
        )
    )
    ordered_conflicts = tuple(
        sorted(conflicts, key=lambda conflict: conflict.target_relative_path)
    )
    projected_state = PreviousState(
        targets=tuple(projected_targets[path] for path in sorted(projected_targets))
    )
    return SyncPlan(
        actions=ordered_actions,
        ignored=ordered_ignored,
        conflicts=ordered_conflicts,
        projected_state=projected_state,
        summary=summarize(ordered_actions, ordered_ignored, ordered_conflicts),
    )
