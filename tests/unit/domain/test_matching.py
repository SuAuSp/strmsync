"""Matching, naming, range, and path mapping tests."""

from strmsync.domain import (
    CreateTarget,
    CurrentSnapshot,
    IgnoreReason,
    NamingRule,
    OutputKind,
    PathMapping,
    PreviousState,
    SourceFile,
    build_plan,
    map_media_path,
)
from tests.unit.domain.helpers import make_rule, make_task


def test_first_source_creates_strm_with_mapped_content() -> None:
    plan = build_plan(
        make_task(),
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [01] 1080p.mp4"),)),
    )

    assert plan.actions == (
        CreateTarget(
            episode=1,
            rule_key="video",
            output_kind=OutputKind.STRM,
            source_relative_path="Show [01] 1080p.mp4",
            target_relative_path="S01E01.strm",
            rendered_content="/videos/show/Show [01] 1080p.mp4\n",
        ),
    )
    assert plan.summary.create_count == 1
    assert plan.projected_state.targets[0].active_source == "Show [01] 1080p.mp4"


def test_unmatched_source_is_ignored() -> None:
    plan = build_plan(
        make_task(),
        PreviousState(),
        CurrentSnapshot((SourceFile("readme.txt"),)),
    )

    assert plan.actions == ()
    assert plan.ignored[0].reason is IgnoreReason.NO_RULE_MATCHED


def test_episode_range_is_inclusive() -> None:
    task = make_task(first_episode=2, last_episode=3)
    plan = build_plan(
        task,
        PreviousState(),
        CurrentSnapshot(
            tuple(SourceFile(f"Show [{episode:02d}].mp4") for episode in range(1, 5))
        ),
    )

    assert [action.episode for action in plan.actions] == [2, 3]
    assert [item.reason for item in plan.ignored] == [
        IgnoreReason.BELOW_EPISODE_RANGE,
        IgnoreReason.ABOVE_EPISODE_RANGE,
    ]


def test_episode_offset_is_applied_before_range_check() -> None:
    rule = make_rule(episode_offset=1)
    plan = build_plan(
        make_task(rules=(rule,), first_episode=1, last_episode=1),
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [00].mp4"),)),
    )

    assert plan.actions[0].episode == 1
    assert plan.actions[0].target_relative_path == "S01E01.strm"


def test_copy_rule_has_no_rendered_content() -> None:
    subtitle_rule = NamingRule(
        rule_key="subtitle",
        source_pattern=r"Show \[(\d{2})\].*\.ass$",
        output_kind=OutputKind.COPY,
        target_suffix=".default.chs.ass",
        destination_template="S01E%02d",
    )
    plan = build_plan(
        make_task(rules=(subtitle_rule,)),
        PreviousState(),
        CurrentSnapshot((SourceFile("Show [01].ass"),)),
    )

    action = plan.actions[0]
    assert isinstance(action, CreateTarget)
    assert action.output_kind is OutputKind.COPY
    assert action.rendered_content is None
    assert action.target_relative_path == "S01E01.default.chs.ass"


def test_longest_matching_path_mapping_wins() -> None:
    task = make_task(
        path_mappings=(
            PathMapping("/srv", "/generic"),
            PathMapping("/srv/downloads", "/videos"),
        )
    )
    assert map_media_path(task, "Show [01].mp4") == "/videos/show/Show [01].mp4"


def test_unmapped_source_keeps_host_path() -> None:
    task = make_task(path_mappings=())
    assert map_media_path(task, "Show [01].mp4") == "/srv/downloads/show/Show [01].mp4"


def test_root_path_mapping_joins_without_losing_separator() -> None:
    task = make_task(path_mappings=(PathMapping("/", "/media"),))
    assert map_media_path(task, "Show [01].mp4") == "/media/srv/downloads/show/Show [01].mp4"


def test_input_file_order_does_not_change_plan() -> None:
    files = (
        SourceFile("Show [01] v1.mp4"),
        SourceFile("Show [01] v2.mp4"),
        SourceFile("Show [02].mp4"),
    )

    forward = build_plan(make_task(), PreviousState(), CurrentSnapshot(files))
    reverse = build_plan(make_task(), PreviousState(), CurrentSnapshot(tuple(reversed(files))))

    assert forward == reverse


def test_same_rule_sources_are_versions_not_conflicts() -> None:
    plan = build_plan(
        make_task(rules=(make_rule(),)),
        PreviousState(),
        CurrentSnapshot(
            (
                SourceFile("Show [01] v1.mp4"),
                SourceFile("Show [01] v2.mp4"),
            )
        ),
    )

    assert plan.conflicts == ()
    action = plan.actions[0]
    assert isinstance(action, CreateTarget)
    assert action.source_relative_path == "Show [01] v2.mp4"
    assert len(plan.projected_state.targets[0].versions) == 2


def test_current_legacy_configuration_produces_expected_target() -> None:
    rule = NamingRule(
        rule_key="main-video",
        source_pattern=r"\[Nekomoe kissaten\]\[Apocalypse Hotel\]\[(\d{2}).*mp4",
        output_kind=OutputKind.STRM,
        target_suffix=".strm",
        destination_template="S01E%02d - 简日内嵌★喵萌奶茶屋",
    )
    task = make_task(
        source_root="/srv/downloads/anime/末日后酒店 (BDRip;简日内嵌)【喵萌奶茶屋】",
        destination_root="/srv/library/ANIME/末日后酒店 (2025)/S01",
        rules=(rule,),
    )
    filename = "[Nekomoe kissaten][Apocalypse Hotel][01][BDRip][1080p].mp4"

    plan = build_plan(
        task,
        PreviousState(),
        CurrentSnapshot((SourceFile(filename),)),
    )

    action = plan.actions[0]
    assert isinstance(action, CreateTarget)
    assert action.target_relative_path == "S01E01 - 简日内嵌★喵萌奶茶屋.strm"
    assert action.rendered_content == (
        "/videos/anime/末日后酒店 (BDRip;简日内嵌)【喵萌奶茶屋】/"
        + filename
        + "\n"
    )
