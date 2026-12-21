"""Small factories shared by domain tests."""

from strmsync.domain import (
    ManagedTarget,
    NamingRule,
    OutputKind,
    PathMapping,
    SourceVersion,
    TaskConfig,
)

VIDEO_PATTERN = r"Show \[(\d{2})\].*\.mp4$"


def make_rule(
    *,
    rule_key: str = "video",
    source_pattern: str = VIDEO_PATTERN,
    output_kind: OutputKind = OutputKind.STRM,
    target_suffix: str = ".strm",
    destination_template: str = "S01E%02d",
    episode_offset: int = 0,
    priority: int = 0,
) -> NamingRule:
    return NamingRule(
        rule_key=rule_key,
        source_pattern=source_pattern,
        output_kind=output_kind,
        target_suffix=target_suffix,
        destination_template=destination_template,
        episode_offset=episode_offset,
        priority=priority,
    )


def make_task(
    *,
    task_key: str = "show-s01",
    source_root: str = "/srv/downloads/show",
    destination_root: str = "/srv/library/show/S01",
    rules: tuple[NamingRule, ...] | None = None,
    path_mappings: tuple[PathMapping, ...] = (PathMapping("/srv/downloads", "/videos"),),
    first_episode: int = 1,
    last_episode: int | None = None,
) -> TaskConfig:
    return TaskConfig(
        task_key=task_key,
        source_root=source_root,
        destination_root=destination_root,
        rules=rules or (make_rule(),),
        path_mappings=path_mappings,
        first_episode=first_episode,
        last_episode=last_episode,
    )


class _Unset:
    pass


_UNSET = _Unset()


def make_target(
    *source_paths: str,
    active_source: str | None = None,
    rule: NamingRule | None = None,
    fingerprints: tuple[str | None, ...] | None = None,
    rendered_content: str | None | _Unset = _UNSET,
) -> ManagedTarget:
    selected_rule = rule or make_rule()
    selected_active = active_source or source_paths[-1]
    selected_fingerprints = fingerprints or tuple(None for _ in source_paths)
    versions = tuple(
        SourceVersion(path, fingerprint)
        for path, fingerprint in zip(source_paths, selected_fingerprints, strict=True)
    )
    resolved_content: str | None
    if isinstance(rendered_content, _Unset):
        resolved_content = (
            f"/videos/show/{selected_active}\n"
            if selected_rule.output_kind is OutputKind.STRM
            else None
        )
    else:
        resolved_content = rendered_content
    return ManagedTarget(
        target_relative_path="S01E01" + selected_rule.target_suffix,
        episode=1,
        rule_key=selected_rule.rule_key,
        output_kind=selected_rule.output_kind,
        versions=versions,
        active_source=selected_active,
        rendered_content=resolved_content,
    )
