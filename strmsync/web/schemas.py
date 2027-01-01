"""Validated HTTP request and response contracts."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from strmsync.domain import OutputKind
from strmsync.infrastructure.filesystem import DirectoryScope, PathStatus


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PathMappingRequest(ApiModel):
    source_prefix: str = Field(min_length=1)
    media_prefix: str = Field(min_length=1)


class NamingRuleRequest(ApiModel):
    rule_key: str = Field(min_length=1)
    source_pattern: str = Field(min_length=1)
    output_kind: OutputKind
    target_suffix: str
    destination_template: str = Field(min_length=1)
    episode_offset: int = 0
    priority: int = 0
    version_key: str = ""


class TaskDraftRequest(ApiModel):
    task_key: str = Field(min_length=1)
    source_root: str = Field(min_length=1)
    destination_root: str = Field(min_length=1)
    rules: list[NamingRuleRequest] = Field(min_length=1)
    path_mappings: list[PathMappingRequest] = Field(default_factory=list)
    first_episode: int = 1
    last_episode: int | None = None
    create_destination_if_missing: bool = False
    overwrite_existing: bool = False
    companion_cleanup_suffixes: list[str] = Field(default_factory=list)


class TaskMutationRequest(TaskDraftRequest):
    confirmed: bool = False
    confirm_destination_creation: bool = False


class TaskResponse(ApiModel):
    id: int
    task_key: str
    source_root: str
    destination_root: str
    rules: list[NamingRuleRequest]
    path_mappings: list[PathMappingRequest]
    first_episode: int
    last_episode: int | None
    create_destination_if_missing: bool
    overwrite_existing: bool = False
    companion_cleanup_suffixes: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PlanSummaryResponse(ApiModel):
    create_count: int
    update_count: int
    fallback_count: int
    delete_count: int
    history_removal_count: int
    ignored_count: int
    conflict_count: int


class ActionResponse(ApiModel):
    type: str
    target_relative_path: str
    episode: int
    rule_key: str
    output_kind: OutputKind | None = None
    source_relative_path: str | None = None
    previous_source: str | None = None
    removed_source: str | None = None
    fallback_source: str | None = None
    removed_sources: list[str] | None = None
    reason: str | None = None


class IgnoredSourceResponse(ApiModel):
    relative_path: str
    reason: str
    rule_key: str | None
    detail: str | None


class ConflictResponse(ApiModel):
    target_relative_path: str
    sources: list[str]
    rule_keys: list[str]
    reason: str
    detail: str


class PlanResponse(ApiModel):
    actions: list[ActionResponse]
    ignored: list[IgnoredSourceResponse]
    conflicts: list[ConflictResponse]
    summary: PlanSummaryResponse


class PathValidationResponse(ApiModel):
    path: str
    status: PathStatus
    allowed_root: str | None
    reason: str | None
    readable: bool
    writable: bool


class PreparationResponse(ApiModel):
    valid: bool
    source: PathValidationResponse
    destination: PathValidationResponse
    plan: PlanResponse | None
    errors: list[str]
    warnings: list[str]
    companion_deletions: list[str] = Field(default_factory=list)


class DirectoryEntryResponse(ApiModel):
    name: str
    path: str
    readable: bool
    writable: bool


class DirectoryValidationRequest(ApiModel):
    scope: DirectoryScope
    path: str = Field(min_length=1)


class RuleTestRequest(ApiModel):
    pattern: str = Field(max_length=512)
    filename: str = Field(max_length=512)
    episode_offset: int = 0


class RuleTestResponse(ApiModel):
    matched: bool
    episode: int | None
    error: str | None


class ScheduleStartRequest(ApiModel):
    interval_seconds: int = Field(ge=1, le=86400 * 30)


class ScheduleResponse(ApiModel):
    task_id: int
    enabled: bool
    interval_seconds: int
    next_run_at: datetime | None
    updated_at: datetime
    runner_active: bool | None = None
    scan_active: bool | None = None


class ActionLogResponse(ApiModel):
    position: int
    action_type: str
    target_relative_path: str
    status: str
    message: str


class SyncRunResponse(ApiModel):
    id: int
    task_id: int
    status: str
    dry_run: bool
    started_at: datetime
    finished_at: datetime | None
    summary: PlanSummaryResponse
    actions: list[ActionLogResponse]
    error: str | None


class SyncResultResponse(ApiModel):
    task: TaskResponse
    run_id: int
    status: str
    plan: PlanResponse
    succeeded: bool


class PreviewResponse(ApiModel):
    task: TaskResponse
    plan: PlanResponse
    warnings: list[str] = Field(default_factory=list)
    companion_deletions: list[str] = Field(default_factory=list)


class ErrorResponse(ApiModel):
    code: str
    message: str


class AIStatusResponse(ApiModel):
    ai_enabled: bool
    tmdb_enabled: bool
    model: str | None = None
    preferences: str = ""
    default_preferences_template: str = ""


class AIPreferencesRequest(ApiModel):
    naming_preferences: str = ""


class AIPreferencesResponse(ApiModel):
    naming_preferences: str


class AISuggestTaskRequest(ApiModel):
    source_root: str = Field(min_length=1, max_length=1024)
    destination_root: str | None = Field(default=None, max_length=1024)
    user_hint: str = Field(default="", max_length=1000)
    tmdb_id: int | None = None


class AIRuleDraftResponse(ApiModel):
    source_pattern: str
    output_kind: OutputKind
    target_suffix: str
    episode_offset: int = 0


class AIVersionDraftResponse(ApiModel):
    destination_template: str
    priority: int
    rules: list[AIRuleDraftResponse]


class AIDraftResponse(ApiModel):
    task_key: str
    source_root: str
    destination_root: str
    first_episode: int
    last_episode: int | None
    create_destination_if_missing: bool
    overwrite_existing: bool
    companion_cleanup_suffixes: list[str]
    path_mappings: list[PathMappingRequest]
    versions: list[AIVersionDraftResponse]


class TMDBSeasonResponse(ApiModel):
    season_number: int
    name: str
    episode_count: int
    air_date: str


class TMDBShowSummaryResponse(ApiModel):
    id: int
    name: str
    original_name: str
    first_air_date: str
    year: str


class TMDBShowDetailResponse(ApiModel):
    id: int
    name: str
    original_name: str
    first_air_date: str
    year: str
    seasons: list[TMDBSeasonResponse]


class AISuggestTaskResponse(ApiModel):
    draft: AIDraftResponse
    reasoning: str
    plan_summary: PlanSummaryResponse | None = None
    validation_warnings: list[str] = Field(default_factory=list)
    tmdb_selected: TMDBShowDetailResponse | None = None
    tmdb_candidates: list[TMDBShowSummaryResponse] = Field(default_factory=list)
    reused_existing_directory: str | None = None
    reused_match_reason: str | None = None
