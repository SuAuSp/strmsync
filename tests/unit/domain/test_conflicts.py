"""Rule priority and target conflict tests."""

from strmsync.domain import (
    ConflictReason,
    CreateTarget,
    CurrentSnapshot,
    IgnoreReason,
    PreviousState,
    SourceFile,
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
