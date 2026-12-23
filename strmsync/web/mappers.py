"""Conversions between HTTP schemas and application/domain records."""

from dataclasses import fields
from typing import Any

from strmsync.application import StoredSyncRun, StoredTask, TaskDraft, TaskPreparation
from strmsync.domain import NamingRule, PathMapping, SyncPlan, TaskConfig
from strmsync.infrastructure.filesystem import PathValidation
from strmsync.scheduler import ManagedScheduleStatus
from strmsync.web.schemas import (
    ActionLogResponse,
    ActionResponse,
    ConflictResponse,
    IgnoredSourceResponse,
    NamingRuleRequest,
    PathMappingRequest,
    PathValidationResponse,
    PlanResponse,
    PlanSummaryResponse,
    PreparationResponse,
    ScheduleResponse,
    SyncRunResponse,
    TaskDraftRequest,
    TaskResponse,
)


def to_draft(request: TaskDraftRequest) -> TaskDraft:
    return TaskDraft(
        config=TaskConfig(
            task_key=request.task_key,
            source_root=request.source_root,
            destination_root=request.destination_root,
            rules=tuple(NamingRule(**rule.model_dump()) for rule in request.rules),
            path_mappings=tuple(PathMapping(**item.model_dump()) for item in request.path_mappings),
            first_episode=request.first_episode,
            last_episode=request.last_episode,
        ),
        create_destination_if_missing=request.create_destination_if_missing,
        overwrite_existing=request.overwrite_existing,
        companion_cleanup_suffixes=tuple(request.companion_cleanup_suffixes),
    )


def task_response(task: StoredTask) -> TaskResponse:
    config = task.config
    return TaskResponse(
        id=task.id,
        task_key=config.task_key,
        source_root=config.source_root,
        destination_root=config.destination_root,
        rules=[NamingRuleRequest.model_validate(vars_from_slots(rule)) for rule in config.rules],
        path_mappings=[
            PathMappingRequest.model_validate(vars_from_slots(item))
            for item in config.path_mappings
        ],
        first_episode=config.first_episode,
        last_episode=config.last_episode,
        create_destination_if_missing=task.create_destination_if_missing,
        overwrite_existing=task.overwrite_existing,
        companion_cleanup_suffixes=list(task.companion_cleanup_suffixes),
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def vars_from_slots(value: Any) -> dict[str, Any]:
    return {field.name: getattr(value, field.name) for field in fields(value)}


def validation_response(value: PathValidation) -> PathValidationResponse:
    return PathValidationResponse(
        path=str(value.path), status=value.status,
        allowed_root=str(value.allowed_root) if value.allowed_root else None,
        reason=value.reason, readable=value.readable, writable=value.writable,
    )


def plan_response(plan: SyncPlan) -> PlanResponse:
    actions = []
    for action in plan.actions:
        data = vars_from_slots(action)
        data.pop("rendered_content", None)
        actions.append(ActionResponse.model_validate({"type": type(action).__name__, **data}))
    return PlanResponse(
        actions=actions,
        ignored=[
            IgnoredSourceResponse.model_validate(vars_from_slots(item)) for item in plan.ignored
        ],
        conflicts=[
            ConflictResponse.model_validate(vars_from_slots(item)) for item in plan.conflicts
        ],
        summary=PlanSummaryResponse.model_validate(vars_from_slots(plan.summary)),
    )


def preparation_response(value: TaskPreparation) -> PreparationResponse:
    return PreparationResponse(
        valid=value.valid,
        source=validation_response(value.source),
        destination=validation_response(value.destination),
        plan=plan_response(value.plan) if value.plan else None,
        errors=list(value.errors),
        warnings=list(value.warnings),
        companion_deletions=list(value.companion_deletions),
    )


def schedule_response(value: ManagedScheduleStatus) -> ScheduleResponse:
    return ScheduleResponse.model_validate(
        {
            **vars_from_slots(value.schedule),
            "runner_active": value.runner_active,
            "scan_active": value.scan_active,
        }
    )


def run_response(value: StoredSyncRun) -> SyncRunResponse:
    return SyncRunResponse(
        id=value.id, task_id=value.task_id, status=value.status,
        dry_run=value.dry_run, started_at=value.started_at,
        finished_at=value.finished_at,
        summary=PlanSummaryResponse.model_validate(vars_from_slots(value.summary)),
        actions=[
            ActionLogResponse.model_validate(vars_from_slots(item)) for item in value.actions
        ],
        error=value.error,
    )
