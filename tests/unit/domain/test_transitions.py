"""Create, update, fallback, and deletion transition tests."""

from strmsync.domain import (
    CurrentSnapshot,
    DeleteReason,
    DeleteTarget,
    FallbackTarget,
    IgnoreReason,
    OutputKind,
    PathMapping,
    PreviousState,
    RemoveHistoricalVersion,
    SourceFile,
    UpdateReason,
    UpdateTarget,
    build_plan,
)
from tests.unit.domain.helpers import make_rule, make_target, make_task


def test_new_version_updates_existing_target() -> None:
    previous = PreviousState((make_target("Show [01] v1.mp4"),))
    current = CurrentSnapshot(
        (
            SourceFile("Show [01] v2.mp4"),
            SourceFile("Show [01] v1.mp4"),
        )
    )

    plan = build_plan(make_task(), previous, current)

    action = plan.actions[0]
    assert isinstance(action, UpdateTarget)
    assert action.previous_source == "Show [01] v1.mp4"
    assert action.source_relative_path == "Show [01] v2.mp4"
    assert action.reason is UpdateReason.NEW_VERSION


def test_removing_active_version_falls_back() -> None:
    previous = PreviousState(
        (
            make_target(
                "Show [01] v1.mp4",
                "Show [01] v2.mp4",
            ),
        )
    )
    current = CurrentSnapshot((SourceFile("Show [01] v1.mp4"),))

    plan = build_plan(make_task(), previous, current)

    assert isinstance(plan.actions[0], FallbackTarget)
    assert plan.actions[0].removed_source == "Show [01] v2.mp4"
    assert plan.actions[0].fallback_source == "Show [01] v1.mp4"
    assert plan.projected_state.targets[0].active_source == "Show [01] v1.mp4"


def test_removing_last_source_deletes_managed_target() -> None:
    previous = PreviousState((make_target("Show [01].mp4"),))

    plan = build_plan(make_task(), previous, CurrentSnapshot())

    action = plan.actions[0]
    assert isinstance(action, DeleteTarget)
    assert action.reason is DeleteReason.LAST_SOURCE_REMOVED
    assert plan.projected_state.targets == ()


def test_existing_but_no_longer_matching_source_deletes_managed_target() -> None:
    previous = PreviousState((make_target("Show [01].mp4"),))
    task = make_task(rules=(make_rule(source_pattern=r"Renamed \[(\d{2})\]\.mp4$"),))

    plan = build_plan(
        task,
        previous,
        CurrentSnapshot((SourceFile("Show [01].mp4"),)),
    )

    action = plan.actions[0]
    assert isinstance(action, DeleteTarget)
    assert action.reason is DeleteReason.NO_MATCHING_SOURCE


def test_unmanaged_missing_source_never_produces_delete() -> None:
    plan = build_plan(make_task(), PreviousState(), CurrentSnapshot())
    assert plan.actions == ()
    assert plan.summary.delete_count == 0


def test_removing_non_active_version_only_cleans_history() -> None:
    previous = PreviousState(
        (
            make_target(
                "Show [01] v1.mp4",
                "Show [01] v2.mp4",
            ),
        )
    )
    current = CurrentSnapshot((SourceFile("Show [01] v2.mp4"),))

    plan = build_plan(make_task(), previous, current)

    assert isinstance(plan.actions[0], RemoveHistoricalVersion)
    assert plan.actions[0].source_relative_path == "Show [01] v1.mp4"
    assert plan.projected_state.targets[0].active_source == "Show [01] v2.mp4"


def test_unchanged_target_is_reported_without_action() -> None:
    previous = PreviousState((make_target("Show [01].mp4"),))
    current = CurrentSnapshot((SourceFile("Show [01].mp4"),))

    plan = build_plan(make_task(), previous, current)

    assert plan.actions == ()
    assert plan.ignored[0].reason is IgnoreReason.UNCHANGED


def test_changed_copy_fingerprint_updates_target() -> None:
    copy_rule = make_rule(
        output_kind=OutputKind.COPY,
        target_suffix=".ass",
        source_pattern=r"Show \[(\d{2})\].*\.ass$",
    )
    previous = PreviousState(
        (
            make_target(
                "Show [01].ass",
                rule=copy_rule,
                fingerprints=("old",),
            ),
        )
    )
    current = CurrentSnapshot((SourceFile("Show [01].ass", fingerprint="new"),))

    plan = build_plan(make_task(rules=(copy_rule,)), previous, current)

    action = plan.actions[0]
    assert isinstance(action, UpdateTarget)
    assert action.reason is UpdateReason.SOURCE_CHANGED
    assert action.rendered_content is None


def test_strm_fingerprint_change_does_not_rewrite_identical_pointer() -> None:
    previous = PreviousState(
        (
            make_target(
                "Show [01].mp4",
                fingerprints=("old",),
            ),
        )
    )
    current = CurrentSnapshot((SourceFile("Show [01].mp4", fingerprint="new"),))

    plan = build_plan(make_task(), previous, current)

    assert plan.actions == ()
    assert plan.projected_state.targets[0].versions[0].fingerprint == "new"


def test_active_removal_with_new_version_is_update_not_fallback() -> None:
    previous = PreviousState(
        (
            make_target(
                "Show [01] v1.mp4",
                "Show [01] v2.mp4",
            ),
        )
    )
    current = CurrentSnapshot(
        (
            SourceFile("Show [01] v1.mp4"),
            SourceFile("Show [01] v3.mp4"),
        )
    )

    plan = build_plan(make_task(), previous, current)

    action = plan.actions[0]
    assert isinstance(action, UpdateTarget)
    assert action.source_relative_path == "Show [01] v3.mp4"
    assert action.reason is UpdateReason.ACTIVE_SOURCE_REMOVED


def test_projected_versions_keep_history_then_append_sorted_new_sources() -> None:
    previous = PreviousState((make_target("Show [01] v2.mp4"),))
    current = CurrentSnapshot(
        (
            SourceFile("Show [01] v3.mp4"),
            SourceFile("Show [01] v1.mp4"),
            SourceFile("Show [01] v2.mp4"),
        )
    )

    plan = build_plan(make_task(), previous, current)

    assert [
        version.source_relative_path for version in plan.projected_state.targets[0].versions
    ] == [
        "Show [01] v2.mp4",
        "Show [01] v1.mp4",
        "Show [01] v3.mp4",
    ]
    assert plan.projected_state.targets[0].active_source == "Show [01] v3.mp4"


def test_path_mapping_change_updates_existing_strm_target() -> None:
    current = CurrentSnapshot((SourceFile("Show [01].mp4"),))
    initial = build_plan(make_task(), PreviousState(), current)
    assert initial.projected_state.targets[0].rendered_content == "/videos/show/Show [01].mp4\n"

    remapped_task = make_task(path_mappings=(PathMapping("/srv/downloads", "/media/anime"),))
    updated = build_plan(remapped_task, initial.projected_state, current)

    assert len(updated.actions) == 1
    action = updated.actions[0]
    assert isinstance(action, UpdateTarget)
    expected = "/media/anime/show/Show [01].mp4\n"
    assert action.reason is UpdateReason.CONTENT_CHANGED
    assert action.rendered_content == expected
    assert updated.projected_state.targets[0].rendered_content == expected

    steady = build_plan(remapped_task, updated.projected_state, current)
    assert steady.actions == ()
    assert steady.ignored[0].reason is IgnoreReason.UNCHANGED


def test_legacy_strm_state_without_rendered_content_refreshes_once() -> None:
    previous = PreviousState((make_target("Show [01].mp4", rendered_content=None),))
    current = CurrentSnapshot((SourceFile("Show [01].mp4"),))
    task = make_task(path_mappings=(PathMapping("/srv/downloads", "/media/new"),))

    refreshed = build_plan(task, previous, current)
    assert len(refreshed.actions) == 1
    assert isinstance(refreshed.actions[0], UpdateTarget)
    assert refreshed.actions[0].reason is UpdateReason.CONTENT_CHANGED
    assert refreshed.actions[0].rendered_content == "/media/new/show/Show [01].mp4\n"

    next_plan = build_plan(task, refreshed.projected_state, current)
    assert next_plan.actions == ()


def test_windows_drive_letter_case_does_not_break_path_mapping() -> None:
    task = make_task(
        source_root=r"D:\Projects\strmsync\downloads\Show",
        destination_root=r"D:\Projects\strmsync\emby\Show",
        path_mappings=(PathMapping(r"d:\Projects\strmsync\downloads", "/media/anime"),),
    )
    plan = build_plan(task, PreviousState(), CurrentSnapshot((SourceFile("Show [01].mp4"),)))
    assert len(plan.actions) == 1
    assert plan.projected_state.targets[0].rendered_content == "/media/anime/Show/Show [01].mp4\n"

