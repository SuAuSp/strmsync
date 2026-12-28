"""Rule priority and target conflict tests."""

from strmsync.domain import (
    ConflictReason,
    CreateTarget,
    CurrentSnapshot,
    FallbackTarget,
    IgnoreReason,
    OutputKind,
    PreviousState,
    RemoveHistoricalVersion,
    SourceFile,
    UpdateReason,
    UpdateTarget,
    build_plan,
)
from tests.unit.domain.helpers import make_rule, make_target, make_task


def test_equal_priority_rules_for_same_target_create_conflict() -> None:
    group_a = make_rule(rule_key="group-a", source_pattern=r"A \[(\d{2})\]\.mp4$")
    group_b = make_rule(rule_key="group-b", source_pattern=r"B \[(\d{2})\]\.mp4$")
    plan = build_plan(
        make_task(rules=(group_b, group_a)),
        PreviousState(),
        CurrentSnapshot((SourceFile("B [01].mp4"), SourceFile("A [01].mp4"))),
    )

    assert plan.actions == ()
    assert plan.projected_state.targets == ()
    assert plan.conflicts[0].reason is ConflictReason.MULTIPLE_RULES_SAME_TARGET
    assert plan.conflicts[0].rule_keys == ("group-a", "group-b")


def test_higher_priority_rule_wins_same_target() -> None:
    preferred = make_rule(
        rule_key="preferred",
        source_pattern=r"Preferred \[(\d{2})\]\.mp4$",
        priority=10,
    )
    fallback = make_rule(
        rule_key="fallback",
        source_pattern=r"Fallback \[(\d{2})\]\.mp4$",
        priority=1,
    )
    plan = build_plan(
        make_task(rules=(fallback, preferred)),
        PreviousState(),
        CurrentSnapshot(
            (SourceFile("Fallback [01].mp4"), SourceFile("Preferred [01].mp4"))
        ),
    )

    assert plan.conflicts == ()
    action = plan.actions[0]
    assert isinstance(action, CreateTarget)
    assert action.rule_key == "preferred"
    assert action.source_relative_path == "Preferred [01].mp4"
    assert [
        version.source_relative_path for version in plan.projected_state.targets[0].versions
    ] == ["Fallback [01].mp4", "Preferred [01].mp4"]
    assert plan.projected_state.targets[0].active_source == "Preferred [01].mp4"
    assert plan.ignored[0].reason is IgnoreReason.LOWER_PRIORITY


def test_existing_target_rule_mismatch_is_safe_conflict() -> None:
    old_rule = make_rule(rule_key="old")
    new_rule = make_rule(rule_key="new")
    previous = PreviousState((make_target("Show [01].mp4", rule=old_rule),))

    plan = build_plan(
        make_task(rules=(new_rule,)),
        previous,
        CurrentSnapshot((SourceFile("Show [01].mp4"),)),
    )

    assert plan.actions == ()
    assert plan.conflicts[0].reason is ConflictReason.EXISTING_TARGET_RULE_MISMATCH
    assert plan.projected_state == previous


def test_conflict_output_is_deterministic() -> None:
    first = make_rule(rule_key="a", source_pattern=r"A \[(\d{2})\]\.mp4$")
    second = make_rule(rule_key="b", source_pattern=r"B \[(\d{2})\]\.mp4$")
    task = make_task(rules=(second, first))
    files = (SourceFile("B [01].mp4"), SourceFile("A [01].mp4"))

    forward = build_plan(task, PreviousState(), CurrentSnapshot(files))
    reverse = build_plan(task, PreviousState(), CurrentSnapshot(tuple(reversed(files))))

    assert forward == reverse


def test_higher_priority_rule_upgrades_and_falls_back_across_rules() -> None:
    low = make_rule(rule_key="low", source_pattern=r"Low \[(\d{2})\]\.mp4$", priority=60)
    mid = make_rule(rule_key="mid", source_pattern=r"Mid \[(\d{2})\]\.mp4$", priority=80)
    high = make_rule(
        rule_key="high",
        source_pattern=r"High \[(\d{2})(?:v\d+)?\]\.mp4$",
        priority=100,
    )
    task = make_task(rules=(low, mid, high))

    # 1. Start with low-priority release
    plan1 = build_plan(task, PreviousState(), CurrentSnapshot((SourceFile("Low [01].mp4"),)))
    assert isinstance(plan1.actions[0], CreateTarget)
    assert plan1.projected_state.targets[0].rule_key == "low"

    # 2. Mid-priority release arrives -> automatic upgrade while keeping low in versions
    plan2 = build_plan(
        task,
        plan1.projected_state,
        CurrentSnapshot((SourceFile("Low [01].mp4"), SourceFile("Mid [01].mp4"))),
    )
    assert plan2.conflicts == ()
    assert isinstance(plan2.actions[0], UpdateTarget)
    assert plan2.actions[0].reason is UpdateReason.NEW_VERSION
    assert plan2.actions[0].source_relative_path == "Mid [01].mp4"
    assert [
        v.source_relative_path for v in plan2.projected_state.targets[0].versions
    ] == ["Low [01].mp4", "Mid [01].mp4"]
    assert plan2.projected_state.targets[0].rule_key == "mid"

    # 3. High-priority v1 & v2 arrive -> upgrade to high v2, all 4 sources in versions
    plan3 = build_plan(
        task,
        plan2.projected_state,
        CurrentSnapshot(
            (
                SourceFile("Low [01].mp4"),
                SourceFile("Mid [01].mp4"),
                SourceFile("High [01].mp4"),
                SourceFile("High [01v2].mp4"),
            )
        ),
    )
    assert plan3.conflicts == ()
    assert isinstance(plan3.actions[0], UpdateTarget)
    assert plan3.actions[0].source_relative_path == "High [01v2].mp4"
    assert [
        v.source_relative_path for v in plan3.projected_state.targets[0].versions
    ] == ["Low [01].mp4", "Mid [01].mp4", "High [01].mp4", "High [01v2].mp4"]
    assert plan3.projected_state.targets[0].active_source == "High [01v2].mp4"

    # 4. High-priority files removed -> automatic fallback to mid-priority
    plan4 = build_plan(
        task,
        plan3.projected_state,
        CurrentSnapshot((SourceFile("Low [01].mp4"), SourceFile("Mid [01].mp4"))),
    )
    assert plan4.conflicts == ()
    fallbacks = [a for a in plan4.actions if isinstance(a, FallbackTarget)]
    assert len(fallbacks) == 1
    assert fallbacks[0].removed_source == "High [01v2].mp4"
    assert fallbacks[0].fallback_source == "Mid [01].mp4"
    assert plan4.projected_state.targets[0].rule_key == "mid"
    assert plan4.projected_state.targets[0].active_source == "Mid [01].mp4"

    # 5. Low-priority historical file removed -> history-only cleanup
    plan5 = build_plan(
        task,
        plan4.projected_state,
        CurrentSnapshot((SourceFile("Mid [01].mp4"),)),
    )
    assert len(plan5.actions) == 1
    assert isinstance(plan5.actions[0], RemoveHistoricalVersion)
    assert plan5.actions[0].source_relative_path == "Low [01].mp4"

    # 6. Lower-priority file arrives later -> added to versions without rewriting active target
    plan6 = build_plan(
        task,
        plan5.projected_state,
        CurrentSnapshot((SourceFile("Low [01].mp4"), SourceFile("Mid [01].mp4"))),
    )
    assert plan6.actions == ()
    assert [
        v.source_relative_path for v in plan6.projected_state.targets[0].versions
    ] == ["Low [01].mp4", "Mid [01].mp4"]
    assert plan6.projected_state.targets[0].active_source == "Mid [01].mp4"


def test_cross_rule_output_kind_mismatch_still_conflicts() -> None:
    strm_rule = make_rule(
        rule_key="strm",
        source_pattern=r"Show \[(\d{2})\]\.mp4$",
        output_kind=OutputKind.STRM,
        target_suffix=".strm",
        priority=60,
    )
    copy_rule = make_rule(
        rule_key="copy",
        source_pattern=r"Show \[(\d{2})\]\.txt$",
        output_kind=OutputKind.COPY,
        target_suffix=".strm",
        priority=100,
    )
    previous = PreviousState((make_target("Show [01].mp4", rule=strm_rule),))

    plan = build_plan(
        make_task(rules=(strm_rule, copy_rule)),
        previous,
        CurrentSnapshot((SourceFile("Show [01].mp4"), SourceFile("Show [01].txt"))),
    )

    assert plan.actions == ()
    assert plan.conflicts[0].reason is ConflictReason.EXISTING_TARGET_RULE_MISMATCH
    assert plan.projected_state == previous
