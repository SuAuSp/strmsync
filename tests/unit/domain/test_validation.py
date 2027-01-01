"""Planner input validation tests."""

import os
from dataclasses import FrozenInstanceError

import pytest

from strmsync.domain import (
    ConfigurationError,
    CurrentSnapshot,
    ManagedTarget,
    NamingRule,
    OutputKind,
    PathMapping,
    PreviousState,
    SourceFile,
    SourceVersion,
    TaskConfig,
    build_plan,
    map_media_path,
)
from tests.unit.domain.helpers import make_rule, make_target, make_task


def test_valid_input_is_accepted() -> None:
    build_plan(make_task(), PreviousState(), CurrentSnapshot())


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("[", "invalid source_pattern"),
        (r"Show \d+", "exactly one capture group"),
        (r"Show (\d+)-(\d+)", "exactly one capture group"),
    ],
)
def test_rule_requires_one_valid_capture_group(pattern: str, expected: str) -> None:
    task = make_task(rules=(make_rule(source_pattern=pattern),))

    with pytest.raises(ConfigurationError, match=expected):
        build_plan(task, PreviousState(), CurrentSnapshot())


@pytest.mark.parametrize(
    "task",
    [
        make_task(source_root="relative/source"),
        make_task(destination_root="relative/destination"),
        make_task(first_episode=-1),
        make_task(first_episode=2, last_episode=1),
        make_task(task_key=""),
    ],
)
def test_invalid_task_fields_are_rejected(task: TaskConfig) -> None:
    with pytest.raises(ConfigurationError):
        build_plan(task, PreviousState(), CurrentSnapshot())


def test_duplicate_rule_keys_are_rejected() -> None:
    with pytest.raises(ConfigurationError, match="rule_key values must be unique"):
        build_plan(
            make_task(rules=(make_rule(), make_rule(source_pattern=r"Other (\d+)"))),
            PreviousState(),
            CurrentSnapshot(),
        )


@pytest.mark.parametrize(
    "path",
    ["/absolute.mp4", "../escape.mp4", "", "C:escape.mp4", r"D:\escape.mp4"],
)
def test_unsafe_snapshot_path_is_rejected(path: str) -> None:
    with pytest.raises(ConfigurationError, match="unsafe source relative path"):
        build_plan(
            make_task(),
            PreviousState(),
            CurrentSnapshot((SourceFile(path),)),
        )


def test_duplicate_snapshot_path_is_rejected() -> None:
    source = SourceFile("Show [01].mp4")
    with pytest.raises(ConfigurationError, match="must be unique"):
        build_plan(make_task(), PreviousState(), CurrentSnapshot((source, source)))


def test_previous_active_source_must_exist_in_versions() -> None:
    invalid = ManagedTarget(
        target_relative_path="S01E01.strm",
        episode=1,
        rule_key="video",
        output_kind=OutputKind.STRM,
        versions=(SourceVersion("Show [01] v1.mp4"),),
        active_source="Show [01] v2.mp4",
    )

    with pytest.raises(ConfigurationError, match="active_source must be present"):
        build_plan(make_task(), PreviousState((invalid,)), CurrentSnapshot())


def test_previous_active_source_must_be_last_version() -> None:
    invalid = make_target(
        "Show [01] v1.mp4",
        "Show [01] v2.mp4",
        active_source="Show [01] v1.mp4",
    )

    with pytest.raises(ConfigurationError, match="active_source must be the last version"):
        build_plan(make_task(), PreviousState((invalid,)), CurrentSnapshot())


def test_domain_models_are_immutable() -> None:
    task = make_task()
    with pytest.raises(FrozenInstanceError):
        task.task_key = "changed"  # type: ignore[misc]


def test_target_suffix_and_template_are_validated() -> None:
    invalid_suffix = make_rule(target_suffix="strm")
    invalid_template = NamingRule(
        rule_key="bad-template",
        source_pattern=r"Show \[(\d{2})\]",
        output_kind=OutputKind.STRM,
        target_suffix=".strm",
        destination_template="../S01E%02d",
    )

    with pytest.raises(ConfigurationError) as caught:
        build_plan(
            make_task(rules=(invalid_suffix, invalid_template)),
            PreviousState(),
            CurrentSnapshot(),
        )

    assert len(caught.value.errors) == 2


def test_valid_previous_state_factory() -> None:
    target = make_target("Show [01] v1.mp4")
    plan = build_plan(make_task(), PreviousState((target,)), CurrentSnapshot())
    assert plan.summary.delete_count == 1


def test_windows_absolute_roots_are_accepted() -> None:
    task = make_task(
        source_root=r"D:\media\qbit\show",
        destination_root=r"D:\emby\show\S01",
        path_mappings=(PathMapping(r"D:\media\qbit", "/videos"),),
    )

    plan = build_plan(
        task,
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [01].mp4"),)),
    )

    assert plan.summary.create_count == 1


def test_windows_parent_reference_is_rejected() -> None:
    task = make_task(
        source_root=r"D:\media\..\etc",
        path_mappings=(PathMapping(r"D:\media\qbit", "/videos"),),
    )

    with pytest.raises(ConfigurationError, match="source_root must be an absolute path"):
        build_plan(task, PreviousState(), CurrentSnapshot())


def test_windows_absolute_target_template_is_rejected() -> None:
    rule = make_rule(destination_template=r"C:\escape\S01E%02d")

    with pytest.raises(ConfigurationError, match="safe relative path"):
        build_plan(
            make_task(rules=(rule,)),
            PreviousState(),
            CurrentSnapshot(),
        )


@pytest.mark.skipif(os.name != "nt", reason="native separator normalization is Windows-specific")
def test_windows_backslash_roots_render_posix_strm_content() -> None:
    task = make_task(
        source_root=r"D:\media\qbit\show",
        path_mappings=(PathMapping(r"D:\media\qbit", "/videos"),),
    )

    assert map_media_path(task, "Show [01].mp4") == "/videos/show/Show [01].mp4"


def test_dangerous_template_width_and_redos_pattern_are_rejected() -> None:
    huge_width_rule = make_rule(destination_template="S01E%999999999d")
    with pytest.raises(ConfigurationError, match="width exceeds maximum"):
        build_plan(make_task(rules=(huge_width_rule,)), PreviousState(), CurrentSnapshot())

    redos_rule = make_rule(source_pattern=r"(a+)+(\d+)\.mp4$")
    with pytest.raises(ConfigurationError, match="unsafe nested quantifiers"):
        build_plan(make_task(rules=(redos_rule,)), PreviousState(), CurrentSnapshot())

    backslash_suffix = make_rule(target_suffix=r".strm\evil")
    with pytest.raises(ConfigurationError, match="target_suffix"):
        build_plan(make_task(rules=(backslash_suffix,)), PreviousState(), CurrentSnapshot())
