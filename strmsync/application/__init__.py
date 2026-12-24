"""Application use cases coordinating domain code and adapters."""

from strmsync.application.ai_assist_service import (
    DEFAULT_NAMING_PREFERENCES_TEMPLATE,
    AIAssistService,
    AITaskSuggestion,
)
from strmsync.application.auth_service import AuthService
from strmsync.application.directory_service import DirectoryService
from strmsync.application.models import (
    AdminAccount,
    AIPreferences,
    BootstrapAdminResult,
    ScheduleState,
    StoredSyncRun,
    StoredTask,
    SyncOutcome,
    SyncPreview,
    SyncRunStatus,
    TaskDraft,
    TaskOverview,
    TaskPreparation,
)
from strmsync.application.overview_service import TaskOverviewService
from strmsync.application.rule_service import RuleService, RuleTestResult
from strmsync.application.sync_service import SyncService
from strmsync.application.task_service import TaskService
from strmsync.application.versioned_config import (
    FileRuleDraft,
    RuleVersionDraft,
    VersionedTaskDraft,
    expand_flat_config,
    flatten_versioned_config,
)

__all__ = [
    "AIAssistService",
    "AIPreferences",
    "AITaskSuggestion",
    "AdminAccount",
    "AuthService",
    "BootstrapAdminResult",
    "DEFAULT_NAMING_PREFERENCES_TEMPLATE",
    "DirectoryService",
    "FileRuleDraft",
    "RuleService",
    "RuleVersionDraft",
    "RuleTestResult",
    "ScheduleState",
    "StoredSyncRun",
    "StoredTask",
    "SyncOutcome",
    "SyncPreview",
    "SyncRunStatus",
    "SyncService",
    "TaskDraft",
    "TaskOverview",
    "TaskOverviewService",
    "TaskPreparation",
    "TaskService",
    "VersionedTaskDraft",
    "expand_flat_config",
    "flatten_versioned_config",
]
