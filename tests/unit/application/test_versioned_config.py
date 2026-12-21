"""Versioned form configuration adapter tests."""

from strmsync.application import (
    FileRuleDraft,
    RuleVersionDraft,
    TaskDraft,
    VersionedTaskDraft,
    expand_flat_config,
    flatten_versioned_config,
)
from strmsync.domain import NamingRule, OutputKind, TaskConfig


def test_version_shared_fields_are_copied_to_flat_rules() -> None:
    draft = VersionedTaskDraft(
        task_key="show",
        source_root="/source/show",
        destination_root="/library/show",
        versions=(
            RuleVersionDraft(
                version_key="version-a",
                destination_template="S01E%02d",
                priority=100,
                rules=(
                    FileRuleDraft("video", r"Video (\d+)", OutputKind.STRM, ".strm"),
                    FileRuleDraft(
                        "subtitle", r"Subtitle (\d+)", OutputKind.COPY, ".ass", 1
                    ),
                ),
            ),
        ),
    )

    flattened = flatten_versioned_config(draft)

    assert [rule.version_key for rule in flattened.config.rules] == [
        "version-a",
        "version-a",
    ]
    assert [rule.priority for rule in flattened.config.rules] == [100, 100]
    assert [rule.episode_offset for rule in flattened.config.rules] == [0, 1]
    assert expand_flat_config(flattened) == draft


def test_legacy_flat_rules_expand_as_independent_versions() -> None:
    config = TaskConfig(
        task_key="legacy",
        source_root="/source/show",
        destination_root="/library/show",
        rules=(
            NamingRule("video", r"Video (\d+)", OutputKind.STRM, ".strm", "E%02d"),
            NamingRule("subtitle", r"Sub (\d+)", OutputKind.COPY, ".ass", "E%02d"),
        ),
    )

    expanded = expand_flat_config(TaskDraft(config))

    assert [version.version_key for version in expanded.versions] == [
        "legacy:video",
        "legacy:subtitle",
    ]
    assert [len(version.rules) for version in expanded.versions] == [1, 1]
