"""Verify planner compatibility against the frozen legacy task fixture."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from strmsync.domain import (
    CreateTarget,
    CurrentSnapshot,
    IgnoreReason,
    NamingRule,
    OutputKind,
    PathMapping,
    PreviousState,
    SourceFile,
    TaskConfig,
    build_plan,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINE_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "current_task.json"


@pytest.fixture(scope="module")
def baseline() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads(BASELINE_FIXTURE.read_text(encoding="utf-8")),
    )


def _baseline_task(baseline: dict[str, Any]) -> TaskConfig:
    rule = baseline["naming_list"][0]
    suffix, pattern = rule["src"][0]
    return TaskConfig(
        task_key="legacy-baseline",
        source_root=baseline["source_dir"],
        destination_root=baseline["dest_dir"],
        rules=(
            NamingRule(
                rule_key="main-video",
                source_pattern=pattern,
                output_kind=OutputKind.STRM,
                target_suffix=suffix,
                destination_template=rule["dest"],
                episode_offset=rule["episode_offset"],
            ),
        ),
        path_mappings=(PathMapping("/media/downloads", "/videos"),),
        first_episode=baseline["first_episode"],
        last_episode=baseline["last_episode"],
    )


@pytest.mark.parametrize("case_index", [0, 1])
def test_planner_matches_legacy_baseline_naming(
    baseline: dict[str, Any], case_index: int
) -> None:
    case = baseline["matching_cases"][case_index]
    plan = build_plan(
        _baseline_task(baseline),
        PreviousState(),
        CurrentSnapshot((SourceFile(case["filename"]),)),
    )

    assert len(plan.actions) == 1
    action = plan.actions[0]
    assert isinstance(action, CreateTarget)
    assert action.episode == case["episode"]
    assert action.target_relative_path == case["target_name"]
    assert action.rendered_content == case["strm_content"] + "\n"


def test_planner_ignores_unrelated_legacy_filenames(baseline: dict[str, Any]) -> None:
    files = tuple(SourceFile(name) for name in baseline["ignored_filenames"])
    plan = build_plan(_baseline_task(baseline), PreviousState(), CurrentSnapshot(files))

    assert plan.actions == ()
    assert {item.relative_path for item in plan.ignored} == set(
        baseline["ignored_filenames"]
    )
    assert all(item.reason is IgnoreReason.NO_RULE_MATCHED for item in plan.ignored)


def test_file_system_fixtures_are_isolated(
    source_dir: Path, destination_dir: Path, tmp_path: Path
) -> None:
    assert source_dir.parent == tmp_path
    assert destination_dir.parent == tmp_path
    assert not str(source_dir).startswith("/media/downloads")
    assert not str(destination_dir).startswith("/media/library")
