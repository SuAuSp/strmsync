"""Server-rendered dashboard routes."""

import asyncio
import hmac
import json
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from fastapi import APIRouter, Request, status
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.templating import Jinja2Templates

from strmsync.application import (
    FileRuleDraft,
    RuleVersionDraft,
    VersionedTaskDraft,
    expand_flat_config,
    flatten_versioned_config,
)
from strmsync.application.ai_assist_service import DEFAULT_NAMING_PREFERENCES_TEMPLATE
from strmsync.application.exceptions import (
    ConfirmationRequiredError,
    PasswordChangeError,
    SyncExecutionError,
    TaskNotFoundError,
    TaskPreparationError,
    UnsafeTaskUpdateError,
)
from strmsync.application.models import (
    StoredActionLog,
    StoredSyncRun,
    TaskDraft,
    TaskPreparation,
)
from strmsync.application.target_checks import (
    DEFAULT_COMPANION_SUFFIXES,
    ExistingTargetState,
    normalize_companion_suffixes,
)
from strmsync.bootstrap import ApplicationRuntime
from strmsync.domain import OutputKind, PathMapping
from strmsync.domain.exceptions import ConfigurationError
from strmsync.infrastructure.filesystem import DirectoryScope, PathStatus
from strmsync.infrastructure.filesystem.exceptions import FileSystemAdapterError
from strmsync.infrastructure.security import (
    SESSION_COOKIE_NAME,
    SessionAuthManager,
    safe_next_path,
)
from strmsync.scheduler.exceptions import ScheduleNotFoundError
from strmsync.web.mappers import plan_response
from strmsync.web.schemas import PlanResponse

router = APIRouter(include_in_schema=False)
STATIC_DIR = Path(__file__).with_name("static")
templates = Jinja2Templates(directory=Path(__file__).with_name("templates"))
_AUTH_SEMAPHORE = asyncio.Semaphore(4)
_MAX_SSE_STREAMS = 20
_MAX_SCHEDULE_INTERVAL_SECONDS = 86400 * 30


def _static_version(filename: str) -> str:
    try:
        return str((STATIC_DIR / filename).stat().st_mtime_ns)
    except OSError:
        return "0"


templates.env.globals["static_version"] = _static_version

RUN_STATUS_LABELS: dict[str, str] = {
    "running": "扫描中",
    "dry_run": "演练预览",
    "succeeded": "成功",
    "failed": "失败",
    "conflict": "存在冲突",
}

RUN_STATUS_TONES: dict[str, str] = {
    "running": "active",
    "dry_run": "paused",
    "succeeded": "running",
    "failed": "danger",
    "conflict": "warning",
}

ACTION_TYPE_LABELS: dict[str, str] = {
    "CreateTarget": "创建",
    "UpdateTarget": "更新",
    "FallbackTarget": "回退",
    "DeleteTarget": "删除",
    "RemoveHistoricalVersion": "移除历史版本",
}

ACTION_STATUS_LABELS: dict[str, str] = {
    "executed": "成功",
    "succeeded": "成功",
    "failed": "失败",
    "dry_run": "演练",
    "skipped": "已跳过",
}

REASON_LABELS: dict[str, str] = {
    "new_version": "发现更高优先级版本",
    "active_source_removed": "当前源文件已移除",
    "source_changed": "源文件已变更",
    "content_changed": "目标内容已变更（路径映射或配置已更新）",
    "last_source_removed": "最后一个源文件已移除",
    "no_matching_source": "无匹配源文件",
    "no_rule_matched": "未匹配任何规则",
    "below_episode_range": "小于起始集数",
    "above_episode_range": "超过结束集数",
    "invalid_episode": "无法解析有效集数",
    "lower_priority": "低于当前生效版本优先级",
    "unchanged": "内容无变化",
    "multiple_rules_same_target": "多条规则指向同一目标路径",
    "existing_target_rule_mismatch": "目标路径与已记录规则不一致",
}


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def _lookup_filter(mapping: dict[str, str], default: str | None = None) -> Callable[[object], str]:
    def lookup(value: object) -> str:
        text = str(value)
        return mapping.get(text, default if default is not None else text)

    return lookup


def _classify_action_log(action: StoredActionLog) -> dict[str, str]:
    action_type = action.action_type
    status = action.status
    message = action.message or ""
    status_label = ACTION_STATUS_LABELS.get(status, status)

    if action_type == "CreateTarget":
        if status == "skipped" and "already contains the planned content" in message:
            return {
                "kind": "adopt",
                "label": "接管",
                "tone": "info",
                "status_label": status_label,
                "message": "目标已存在且内容一致，已跳过写入并纳入托管",
            }
        if status == "executed" and message.startswith("overwrote "):
            return {
                "kind": "overwrite",
                "label": "覆盖更新",
                "tone": "warning",
                "status_label": status_label,
                "message": "目标已存在且内容不同，已原子替换并纳入托管",
            }
        if status == "failed" and "already exists with different content" in message:
            return {
                "kind": "refused",
                "label": "拒绝覆盖",
                "tone": "danger",
                "status_label": status_label,
                "message": "目标已存在且内容不同，已拒绝覆盖",
            }
        if status == "failed" and "not a regular file" in message:
            return {
                "kind": "refused",
                "label": "拒绝覆盖",
                "tone": "danger",
                "status_label": status_label,
                "message": "目标路径已存在且不是普通文件，已拒绝覆盖",
            }
        return {
            "kind": "create",
            "label": "创建",
            "tone": "danger" if status == "failed" else "create",
            "status_label": status_label,
            "message": "" if status == "executed" and message.startswith("wrote ") else message,
        }

    if action_type == "UpdateTarget":
        return {
            "kind": "update",
            "label": "更新",
            "tone": "danger" if status == "failed" else "info",
            "status_label": status_label,
            "message": "" if status == "executed" and message.startswith("wrote ") else message,
        }

    if action_type == "FallbackTarget":
        return {
            "kind": "fallback",
            "label": "回退",
            "tone": "danger" if status == "failed" else "warning",
            "status_label": status_label,
            "message": (
                "已回退到次优源版本"
                if status == "executed" and message.startswith("wrote ")
                else message
            ),
        }

    if action_type == "DeleteTarget":
        is_companion = (
            message.startswith("deleted companion ")
            or message.startswith("would delete companion ")
            or message.startswith("failed to delete companion ")
        )
        if is_companion:
            detail = (
                "随同名 STRM 文件删除一并清理"
                if status == "executed"
                else message.removeprefix("failed to delete companion ")
            )
            return {
                "kind": "companion",
                "label": "连带清理",
                "tone": "danger",
                "status_label": status_label,
                "message": detail,
            }
        if status == "skipped" and "already absent" in message:
            detail = "目标文件已不存在"
        elif status == "failed" and "not a regular file" in message:
            detail = "目标路径不是普通文件"
        elif status == "executed" and message.startswith("deleted "):
            detail = ""
        else:
            detail = message
        return {
            "kind": "delete",
            "label": "删除",
            "tone": "danger",
            "status_label": status_label,
            "message": detail,
        }

    if action_type == "RemoveHistoricalVersion":
        return {
            "kind": "history",
            "label": "移除历史版本",
            "tone": "muted",
            "status_label": status_label,
            "message": (
                "仅更新历史记录，无文件系统变更"
                if "history-only action" in message
                else message
            ),
        }

    return {
        "kind": "other",
        "label": ACTION_TYPE_LABELS.get(action_type, action_type),
        "tone": "danger" if status == "failed" else "muted",
        "status_label": status_label,
        "message": message,
    }


def _summarize_run_deltas(run: StoredSyncRun) -> list[dict[str, object]]:
    if not run.actions:
        return [
            {
                "text": f"+{run.summary.create_count} 创建",
                "active": bool(run.summary.create_count),
                "tone": "create",
            },
            {
                "text": f"~{run.summary.update_count} 更新",
                "active": bool(run.summary.update_count),
                "tone": "update",
            },
            {
                "text": f"-{run.summary.delete_count} 删除",
                "active": bool(run.summary.delete_count),
                "tone": "delete",
            },
        ]

    counts: dict[str, int] = {
        "create": 0,
        "adopt": 0,
        "overwrite": 0,
        "refused": 0,
        "update": 0,
        "fallback": 0,
        "delete": 0,
        "companion": 0,
        "history": 0,
    }
    for action in run.actions:
        kind = _classify_action_log(action)["kind"]
        if kind in counts:
            counts[kind] += 1

    has_special = any(
        counts[key]
        for key in ("adopt", "overwrite", "refused", "fallback", "companion", "history")
    )
    if not has_special:
        return [
            {
                "text": f"+{counts['create']} 创建",
                "active": bool(counts["create"]),
                "tone": "create",
            },
            {
                "text": f"~{counts['update']} 更新",
                "active": bool(counts["update"]),
                "tone": "update",
            },
            {
                "text": f"-{counts['delete']} 删除",
                "active": bool(counts["delete"]),
                "tone": "delete",
            },
        ]

    specs = (
        ("create", "+", "创建", "create"),
        ("adopt", "", "接管", "update"),
        ("overwrite", "~", "覆盖更新", "warning"),
        ("refused", "", "拒绝覆盖", "delete"),
        ("update", "~", "更新", "update"),
        ("fallback", "", "回退", "warning"),
        ("delete", "-", "删除", "delete"),
        ("companion", "-", "连带清理", "delete"),
        ("history", "", "移除历史", "muted"),
    )
    chips: list[dict[str, object]] = [
        {"text": f"{prefix}{counts[key]} {label}", "active": True, "tone": tone}
        for key, prefix, label, tone in specs
        if counts[key]
    ]
    return chips or [
        {"text": "+0 创建", "active": False, "tone": "create"},
        {"text": "~0 更新", "active": False, "tone": "update"},
        {"text": "-0 删除", "active": False, "tone": "delete"},
    ]


templates.env.filters["run_status_label"] = _lookup_filter(RUN_STATUS_LABELS)
templates.env.filters["run_status_tone"] = _lookup_filter(RUN_STATUS_TONES, "paused")
templates.env.filters["action_type_label"] = _lookup_filter(ACTION_TYPE_LABELS)
templates.env.filters["action_status_label"] = _lookup_filter(ACTION_STATUS_LABELS)
templates.env.filters["action_log_view"] = _classify_action_log
templates.env.filters["run_delta_chips"] = _summarize_run_deltas
templates.env.filters["reason_label"] = _lookup_filter(REASON_LABELS)
templates.env.filters["iso_utc"] = _iso_utc


NOTICE_COOKIE = "strmsync_notice"
NOTICE_MESSAGES: dict[str, tuple[str, str]] = {
    "created": ("success", "任务已创建，可立即扫描或开启定时调度。"),
    "updated": ("success", "任务配置已更新，点击「立即扫描」或等待下次调度即可应用变更。"),
    "scanned": ("success", "扫描已完成，可在下方查看最新运行记录。"),
    "scan_failed": ("danger", "扫描失败，请查看最近同步记录中的错误原因。"),
    "cleaned": ("success", "已清理托管目标文件。"),
    "cleaned_paused": ("success", "已清理托管目标文件，并已暂停定时调度。"),
    "cleanup_failed": ("danger", "清理托管文件失败，请查看最近同步记录中的错误原因。"),
    "source_restored": ("info", "源目录当前已存在，无需手动清理，请直接点击「立即扫描」。"),
    "started": ("success", "定时调度已启动。"),
    "paused": ("info", "定时调度已暂停。"),
    "deleted": ("info", "任务记录已删除（媒体文件未受影响）。"),
    "logged_out": ("info", "已退出登录。"),
    "password_changed": ("success", "密码已更新，其他设备的登录会话已自动失效。"),
}


def _redirect_with_notice(url: str, notice_key: str) -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(NOTICE_COOKIE, notice_key, max_age=30, httponly=True, samesite="lax")
    return response


def _consume_notice(request: Request) -> tuple[str, str] | None:
    key = request.cookies.get(NOTICE_COOKIE)
    return NOTICE_MESSAGES.get(key) if key else None


def _attach_notice_clear(request: Request, response: HTMLResponse) -> HTMLResponse:
    if NOTICE_COOKIE in request.cookies:
        response.delete_cookie(NOTICE_COOKIE)
    return response


def _safe_return_url(raw: object, default: str) -> str:
    value = str(raw or "").strip()
    if value == "/" or (value.startswith("/tasks/") and "//" not in value):
        return value
    return default


def render_error_page(
    request: Request,
    *,
    status_code: int,
    title: str,
    message: str,
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "error.html",
        {"status_code": status_code, "title": title, "message": message},
        status_code=status_code,
    )


def _runtime(request: Request) -> ApplicationRuntime:
    return cast(ApplicationRuntime, request.app.state.runtime)


def _new_draft() -> VersionedTaskDraft:
    return VersionedTaskDraft(
        task_key="",
        source_root="",
        destination_root="",
        versions=(
            RuleVersionDraft(
                uuid4().hex,
                "S01E%02d",
                100,
                (
                    FileRuleDraft(uuid4().hex, r"\D*(\d+).*\.mp4$", OutputKind.STRM, ".strm"),
                    FileRuleDraft(uuid4().hex, r"\D*(\d+).*\.ass$", OutputKind.COPY, ".ass"),
                ),
            ),
        ),
        create_destination_if_missing=True,
    )


def _parse_int(raw: object, field_label: str, *, default: int | None = None) -> int:
    text = str(raw if raw is not None else "").strip()
    if not text:
        if default is not None:
            return default
        raise ConfigurationError((f"{field_label}不能为空。",))
    try:
        return int(text)
    except ValueError as error:
        raise ConfigurationError((f"{field_label}必须是整数。",)) from error


async def _draft_from_request(request: Request) -> VersionedTaskDraft:
    form = await request.form()
    version_indexes = sorted(
        int(key.removeprefix("version_key_"))
        for key in form
        if key.startswith("version_key_") and key.removeprefix("version_key_").isdigit()
    )
    versions: list[RuleVersionDraft] = []
    for version_index in version_indexes:
        prefix = f"rule_key_{version_index}_"
        rule_indexes = sorted(
            int(key.removeprefix(prefix))
            for key in form
            if key.startswith(prefix) and key.removeprefix(prefix).isdigit()
        )
        rules: list[FileRuleDraft] = []
        for rule_index in rule_indexes:
            raw_output = str(form.get(f"rule_output_{version_index}_{rule_index}", ""))
            try:
                output_kind = OutputKind(raw_output)
            except ValueError as error:
                raise ConfigurationError(
                    (f"版本 {version_index + 1} 规则 {rule_index + 1} 的输出方式无效。",)
                ) from error
            rules.append(
                FileRuleDraft(
                    rule_key=str(form.get(f"rule_key_{version_index}_{rule_index}", "")),
                    source_pattern=str(form.get(f"rule_pattern_{version_index}_{rule_index}", "")),
                    output_kind=output_kind,
                    target_suffix=str(form.get(f"rule_suffix_{version_index}_{rule_index}", "")),
                    episode_offset=_parse_int(
                        form.get(f"rule_offset_{version_index}_{rule_index}"),
                        f"版本 {version_index + 1} 规则 {rule_index + 1} 的集数偏移",
                        default=0,
                    ),
                )
            )
        versions.append(
            RuleVersionDraft(
                version_key=str(form.get(f"version_key_{version_index}", "")),
                destination_template=str(form.get(f"version_template_{version_index}", "")),
                priority=_parse_int(
                    form.get(f"version_priority_{version_index}"),
                    f"版本 {version_index + 1} 的优先级",
                ),
                rules=tuple(rules),
            )
        )
    last_episode_value = str(form.get("last_episode", "")).strip()
    mapping_indexes = sorted(
        int(key.removeprefix("mapping_source_"))
        for key in form
        if key.startswith("mapping_source_") and key.removeprefix("mapping_source_").isdigit()
    )
    mappings = tuple(
        PathMapping(
            str(form.get(f"mapping_source_{index}", "")).strip(),
            str(form.get(f"mapping_media_{index}", "")).strip(),
        )
        for index in mapping_indexes
    )
    if not mapping_indexes:
        mapping_source = str(form.get("mapping_source", "")).strip()
        mapping_media = str(form.get("mapping_media", "")).strip()
        mappings = (
            (PathMapping(mapping_source, mapping_media),)
            if mapping_source or mapping_media
            else ()
        )
    companion_suffixes: tuple[str, ...] = ()
    if form.get("cleanup_companions") == "on":
        raw_suffixes = str(form.get("companion_cleanup_suffixes", ""))
        parts = re.split(r"[,，;；\r\n]+", raw_suffixes)
        companion_suffixes = normalize_companion_suffixes(parts)
        if not companion_suffixes:
            raise ConfigurationError(
                ("启用伴随文件清理后，请至少填写一个后缀（如 .nfo, -thumb.jpg）。",)
            )
    return VersionedTaskDraft(
        task_key=str(form.get("task_key", "")),
        source_root=str(form.get("source_root", "")),
        destination_root=str(form.get("destination_root", "")),
        versions=tuple(versions),
        path_mappings=mappings,
        first_episode=_parse_int(form.get("first_episode"), "首集"),
        last_episode=(
            _parse_int(last_episode_value, "末集") if last_episode_value else None
        ),
        create_destination_if_missing=form.get("create_destination_if_missing") == "on",
        overwrite_existing=form.get("overwrite_existing") == "on",
        companion_cleanup_suffixes=companion_suffixes,
    )


def _roots_locked(request: Request, task_id: int | None) -> bool:
    if task_id is None:
        return False
    with suppress(TaskNotFoundError):
        return _runtime(request).overviews.get(task_id).managed_target_count > 0
    return False


def _form_context(
    request: Request,
    draft: VersionedTaskDraft,
    **extra: object,
) -> dict[str, object]:
    runtime = _runtime(request)
    directories = runtime.directories
    ai = runtime.ai_assist
    raw_task_id = extra.get("task_id")
    task_id = raw_task_id if isinstance(raw_task_id, int) else None
    return {
        "draft": draft,
        "default_companion_suffixes": ", ".join(DEFAULT_COMPANION_SUFFIXES),
        "source_roots": directories.roots(DirectoryScope.SOURCE),
        "destination_roots": directories.roots(DirectoryScope.DESTINATION),
        "roots_locked": _roots_locked(request, task_id),
        "ai_enabled": ai.ai_enabled,
        "tmdb_enabled": ai.tmdb_enabled,
        "ai_model": ai.model_name or "",
        "ai_preferences": ai.get_preferences(),
        "default_naming_preferences": DEFAULT_NAMING_PREFERENCES_TEMPLATE,
        **extra,
    }


def _preview_token(request: Request, preparation: TaskPreparation, task_id: int | None) -> str:
    reviewed = (task_id, preparation.draft, preparation.destination.status, preparation.plan)
    return hmac.digest(request.app.state.preview_key, repr(reviewed).encode(), "sha256").hex()


def _reviewed_preview(
    request: Request, token: str, task_id: int | None
) -> Callable[[TaskPreparation], None]:
    def verify(preparation: TaskPreparation) -> None:
        expected = _preview_token(request, preparation, task_id)
        if not hmac.compare_digest(token.encode(), expected.encode()):
            raise ConfirmationRequiredError("Preview changed. Generate a new dry-run preview.")

    return verify


def _plan_display(
    plan: PlanResponse | None,
    create_target_states: Mapping[str, ExistingTargetState],
    *,
    overwrite_existing: bool,
) -> dict[str, object]:
    create_new_count = 0
    adopt_count = 0
    overwrite_count = 0
    blocked_count = 0
    if plan is not None:
        for action in plan.actions:
            if action.type != "CreateTarget":
                continue
            state = create_target_states.get(
                action.target_relative_path, ExistingTargetState.ABSENT
            )
            if state is ExistingTargetState.IDENTICAL:
                adopt_count += 1
            elif state is ExistingTargetState.DIFFERENT:
                if overwrite_existing:
                    overwrite_count += 1
                else:
                    blocked_count += 1
            else:
                create_new_count += 1
    return {
        "create_new_count": create_new_count,
        "adopt_count": adopt_count,
        "overwrite_count": overwrite_count,
        "blocked_count": blocked_count,
        "create_states": {path: state.value for path, state in create_target_states.items()},
        "overwrite_existing": overwrite_existing,
    }


def _prepared_form(
    request: Request,
    draft: VersionedTaskDraft,
    preparation: TaskPreparation,
    task_id: int | None = None,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    token = _preview_token(request, preparation, task_id) if preparation.valid else ""
    rendered_plan = plan_response(preparation.plan) if preparation.plan else None
    return templates.TemplateResponse(
        request,
        "task_form.html",
        _form_context(
            request,
            draft,
            task_id=task_id,
            preparation=preparation,
            review_required=status_code == 409,
            plan=rendered_plan,
            plan_display=_plan_display(
                rendered_plan,
                preparation.create_target_states,
                overwrite_existing=draft.overwrite_existing,
            ),
            companion_deletions=preparation.companion_deletions,
            preview_token=token,
        ),
        status_code=status_code,
    )


def _auth_manager(request: Request) -> SessionAuthManager | None:
    return cast(SessionAuthManager | None, getattr(request.app.state, "auth", None))


def _client_key(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


@router.get("/favicon.ico")
async def favicon() -> RedirectResponse:
    return RedirectResponse("/static/favicon.svg", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    auth = _auth_manager(request)
    next_url = safe_next_path(request.query_params.get("next"))
    if auth is None or getattr(request.state, "auth_user", None):
        return RedirectResponse(next_url, status_code=status.HTTP_303_SEE_OTHER)
    notice = _consume_notice(request)
    response = templates.TemplateResponse(
        request,
        "login.html",
        {"next_url": next_url, "notice": notice, "error": None, "username": ""},
    )
    return _attach_notice_clear(request, response)


@router.post("/login")
async def login_submit(request: Request) -> Response:
    auth = _auth_manager(request)
    if auth is None:
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    form = await request.form()
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    next_url = safe_next_path(str(form.get("next", "")))
    client_key = _client_key(request)

    retry_after = auth.rate_limiter.retry_after(client_key)
    if retry_after > 0:
        response = templates.TemplateResponse(
            request,
            "login.html",
            {
                "next_url": next_url,
                "notice": None,
                "error": f"登录尝试过于频繁，请 {retry_after} 秒后再试。",
                "username": username,
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        response.headers["Retry-After"] = str(retry_after)
        return response

    async with _AUTH_SEMAPHORE:
        credentials_ok = await asyncio.to_thread(auth.verify_credentials, username, password)
    if not credentials_ok:
        auth.rate_limiter.record_failure(client_key)
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "next_url": next_url,
                "notice": None,
                "error": "用户名或密码错误。",
                "username": username,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    auth.rate_limiter.reset(client_key)
    destination = "/account/password" if auth.must_change_password else next_url
    redirect = RedirectResponse(destination, status_code=status.HTTP_303_SEE_OTHER)
    redirect.set_cookie(
        SESSION_COOKIE_NAME,
        auth.create_token(),
        max_age=auth.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=auth.cookie_secure,
        path="/",
    )
    return redirect


@router.get("/account/password", response_class=HTMLResponse)
async def change_password_page(request: Request) -> Response:
    auth = _auth_manager(request)
    if auth is None:
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "change_password.html",
        {
            "must_change": auth.must_change_password,
            "mutable": auth.mutable,
            "username": auth.username,
            "error": None,
        },
    )


@router.post("/account/password")
async def change_password_submit(request: Request) -> Response:
    auth = _auth_manager(request)
    if auth is None:
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    if not auth.mutable:
        return templates.TemplateResponse(
            request,
            "change_password.html",
            {
                "must_change": False,
                "mutable": False,
                "username": auth.username,
                "error": "当前使用配置文件静态凭证，请在配置文件或环境变量中修改密码。",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    form = await request.form()
    username = str(form.get("username", auth.username)).strip()
    current_password = str(form.get("current_password", ""))
    new_password = str(form.get("new_password", ""))
    confirm_password = str(form.get("confirm_password", ""))
    try:
        async with _AUTH_SEMAPHORE:
            updated = await asyncio.to_thread(
                _runtime(request).auth.change_password,
                current_password=current_password,
                new_password=new_password,
                confirm_password=confirm_password,
                new_username=username,
            )
    except PasswordChangeError as error:
        return templates.TemplateResponse(
            request,
            "change_password.html",
            {
                "must_change": auth.must_change_password,
                "mutable": True,
                "username": username or auth.username,
                "error": str(error),
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    auth.update_credentials(
        username=updated.username,
        password_hash=updated.password_hash,
        session_secret=updated.session_secret,
        must_change_password=updated.must_change_password,
    )
    response = _redirect_with_notice("/", "password_changed")
    response.set_cookie(
        SESSION_COOKIE_NAME,
        auth.create_token(),
        max_age=auth.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=auth.cookie_secure,
        path="/",
    )
    return response


@router.post("/logout")
async def logout(request: Request) -> RedirectResponse:
    auth = _auth_manager(request)
    if auth is None:
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    current_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    auth.revoke_token(current_cookie)
    if auth.mutable:
        updated = await asyncio.to_thread(_runtime(request).auth.rotate_session_secret)
        if updated is not None:
            auth.update_credentials(
                username=updated.username,
                password_hash=updated.password_hash,
                session_secret=updated.session_secret,
                must_change_password=updated.must_change_password,
            )
    response = _redirect_with_notice("/login", "logged_out")
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return response


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    overviews = _runtime(request).overviews.list()
    running_count = sum(
        1 for item in overviews if item.schedule is not None and item.schedule.enabled
    )
    issue_count = sum(
        1
        for item in overviews
        if item.latest_run is not None
        and item.latest_run.status.value in {"failed", "conflict"}
    )
    target_total = sum(item.managed_target_count for item in overviews)
    notice = _consume_notice(request)
    response = templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "overviews": overviews,
            "stats": {
                "total": len(overviews),
                "running": running_count,
                "paused": len(overviews) - running_count,
                "issues": issue_count,
                "targets": target_total,
            },
            "notice": notice,
        },
    )
    return _attach_notice_clear(request, response)


@router.get("/tasks/new", response_class=HTMLResponse)
def new_task(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "task_form.html", _form_context(request, _new_draft())
    )


@router.get("/tasks/{task_id}/edit", response_class=HTMLResponse)
def edit_task(task_id: int, request: Request) -> HTMLResponse:
    task = _runtime(request).tasks.get_task(task_id)
    draft = expand_flat_config(
        TaskDraft(
            task.config,
            create_destination_if_missing=task.create_destination_if_missing,
            overwrite_existing=task.overwrite_existing,
            companion_cleanup_suffixes=task.companion_cleanup_suffixes,
        )
    )
    return templates.TemplateResponse(
        request,
        "task_form.html",
        _form_context(request, draft, task_id=task_id),
    )


@router.post("/tasks/validate-step/{step}")
async def validate_step(step: int, request: Request) -> JSONResponse:
    form = await request.form()
    errors: list[str] = []
    runtime = _runtime(request)
    directories = runtime.directories
    task_key = str(form.get("task_key", "")).strip()
    source_root = str(form.get("source_root", ""))
    destination_root = str(form.get("destination_root", ""))
    raw_editing_id = str(form.get("editing_task_id", "")).strip()
    editing_task_id = int(raw_editing_id) if raw_editing_id.isdigit() else None

    source = directories.validate_source(Path(source_root))
    destination = directories.validate_destination(Path(destination_root))
    if not task_key:
        errors.append("任务标识不能为空。")
    elif editing_task_id is None:
        with suppress(TaskNotFoundError):
            runtime.tasks.get_task_by_key(task_key)
            errors.append(f"任务标识“{task_key}”已存在，请更换其他标识。")
    else:
        with suppress(TaskNotFoundError):
            overview = runtime.overviews.get(editing_task_id)
            if overview.task.config.task_key != task_key:
                errors.append("编辑已有任务时不能修改任务标识。")
            if overview.managed_target_count > 0:
                if overview.task.config.source_root != source_root:
                    errors.append("该任务已有同步记录，不能修改源目录。")
                if overview.task.config.destination_root != destination_root:
                    errors.append("该任务已有同步记录，不能修改目标目录。")

    if source.status is PathStatus.INVALID:
        errors.append(source.reason or "源目录不可用。")
    if destination.status is PathStatus.INVALID:
        errors.append(destination.reason or "目标目录不可用。")
    elif (
        destination.status is PathStatus.CREATABLE
        and form.get("create_destination_if_missing") != "on"
    ):
        errors.append("目标目录不存在，请允许创建目录或选择已有目录。")

    raw_first = str(form.get("first_episode", "")).strip()
    raw_last = str(form.get("last_episode", "")).strip()
    try:
        first_ep = _parse_int(raw_first, "首集")
        last_ep = _parse_int(raw_last, "末集") if raw_last else None
    except ConfigurationError as error:
        errors.extend(error.errors)
    else:
        if first_ep < 0:
            errors.append("首集不能小于 0。")
        if last_ep is not None and last_ep < first_ep:
            errors.append("末集不能小于首集。")

    if step >= 2 and not errors:
        try:
            draft = await _draft_from_request(request)
            flatten_versioned_config(replace(draft, path_mappings=()) if step == 2 else draft)
        except ConfigurationError as error:
            errors.extend(error.errors)
        except (KeyError, ValueError):
            errors.append("表单字段无效，请检查规则、集数和优先级。")
    return JSONResponse({"errors": errors}, status_code=400 if errors else 200)


@router.post("/tasks/prepare", response_class=HTMLResponse)
async def prepare_task(request: Request) -> HTMLResponse:
    draft = _new_draft()
    try:
        draft = await _draft_from_request(request)
        preparation = _runtime(request).tasks.prepare_create(
            flatten_versioned_config(draft)
        )
    except ConfigurationError as error:
        return templates.TemplateResponse(
            request,
            "task_form.html",
            _form_context(request, draft, form_errors=error.errors),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return _prepared_form(request, draft, preparation)


@router.post("/tasks/{task_id}/prepare", response_class=HTMLResponse)
async def prepare_task_update(task_id: int, request: Request) -> HTMLResponse:
    draft: VersionedTaskDraft | None = None
    try:
        draft = await _draft_from_request(request)
        preparation = _runtime(request).tasks.prepare_update(
            task_id, flatten_versioned_config(draft)
        )
    except ConfigurationError as error:
        if draft is None:
            draft = _new_draft()
            with suppress(TaskNotFoundError):
                existing = _runtime(request).tasks.get_task(task_id)
                draft = expand_flat_config(
                    TaskDraft(
                        existing.config,
                        create_destination_if_missing=existing.create_destination_if_missing,
                        overwrite_existing=existing.overwrite_existing,
                        companion_cleanup_suffixes=existing.companion_cleanup_suffixes,
                    )
                )
        return templates.TemplateResponse(
            request,
            "task_form.html",
            _form_context(
                request,
                draft,
                form_errors=error.errors,
                task_id=task_id,
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return _prepared_form(request, draft, preparation, task_id)


@router.post("/tasks/create")
async def create_task(request: Request) -> Response:
    form = await request.form()
    tasks = _runtime(request).tasks
    draft = _new_draft()
    try:
        draft = await _draft_from_request(request)
        config = flatten_versioned_config(draft)
    except ConfigurationError as error:
        return templates.TemplateResponse(
            request,
            "task_form.html",
            _form_context(request, draft, form_errors=error.errors),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    token = str(form.get("preview_token", ""))
    try:
        task = tasks.create_task(
            config,
            confirmed=True,
            confirm_destination_creation=form.get("confirm_destination_creation") == "on",
            verify_preparation=_reviewed_preview(request, token, None),
        )
    except (ConfirmationRequiredError, TaskPreparationError):
        return _prepared_form(request, draft, tasks.prepare_create(config), status_code=409)
    return _redirect_with_notice(f"/tasks/{task.id}", "created")


@router.post("/tasks/{task_id}/update")
async def update_task(task_id: int, request: Request) -> Response:
    form = await request.form()
    tasks = _runtime(request).tasks
    draft: VersionedTaskDraft | None = None
    try:
        draft = await _draft_from_request(request)
        config = flatten_versioned_config(draft)
    except ConfigurationError as error:
        if draft is None:
            existing = tasks.get_task(task_id)
            draft = expand_flat_config(
                TaskDraft(
                    existing.config,
                    create_destination_if_missing=existing.create_destination_if_missing,
                    overwrite_existing=existing.overwrite_existing,
                    companion_cleanup_suffixes=existing.companion_cleanup_suffixes,
                )
            )
        return templates.TemplateResponse(
            request,
            "task_form.html",
            _form_context(request, draft, form_errors=error.errors, task_id=task_id),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    token = str(form.get("preview_token", ""))
    try:
        task = tasks.update_task(
            task_id,
            config,
            confirmed=True,
            confirm_destination_creation=form.get("confirm_destination_creation") == "on",
            verify_preparation=_reviewed_preview(request, token, task_id),
        )
    except (ConfirmationRequiredError, TaskPreparationError, UnsafeTaskUpdateError):
        preparation = tasks.prepare_update(task_id, config)
        return _prepared_form(request, draft, preparation, task_id, status_code=409)
    return _redirect_with_notice(f"/tasks/{task.id}", "updated")


@router.get("/tasks/{task_id}", response_class=HTMLResponse)
def task_detail(task_id: int, request: Request) -> HTMLResponse:
    runtime = _runtime(request)
    overview = runtime.overviews.get(task_id)
    source_validation = runtime.directories.validate_source(
        Path(overview.task.config.source_root)
    )
    source_missing = (
        source_validation.status is PathStatus.INVALID
        and source_validation.reason == "source directory does not exist"
    )
    versioned = expand_flat_config(
        TaskDraft(
            overview.task.config,
            create_destination_if_missing=overview.task.create_destination_if_missing,
            overwrite_existing=overview.task.overwrite_existing,
            companion_cleanup_suffixes=overview.task.companion_cleanup_suffixes,
        )
    )
    notice = _consume_notice(request)
    response = templates.TemplateResponse(
        request,
        "task_detail.html",
        {
            "overview": overview,
            "versions": versioned.versions,
            "history": runtime.sync.get_history(task_id),
            "sidebar_tasks": runtime.overviews.list(),
            "source_missing": source_missing,
            "notice": notice,
        },
    )
    return _attach_notice_clear(request, response)


@router.get("/tasks/{task_id}/preview", response_class=HTMLResponse)
def task_preview(task_id: int, request: Request) -> HTMLResponse:
    runtime = _runtime(request)
    try:
        preview = runtime.sync.preview(task_id)
    except FileSystemAdapterError as error:
        overview = runtime.overviews.get(task_id)
        return templates.TemplateResponse(
            request,
            "task_preview.html",
            {
                "task": overview.task,
                "plan": None,
                "source_error": str(error),
                "source_missing": str(error) == "source directory does not exist",
                "managed_target_count": overview.managed_target_count,
                "sidebar_tasks": runtime.overviews.list(),
            },
        )
    rendered_plan = plan_response(preview.plan)
    return templates.TemplateResponse(
        request,
        "task_preview.html",
        {
            "task": preview.task,
            "plan": rendered_plan,
            "plan_display": _plan_display(
                rendered_plan,
                preview.create_target_states,
                overwrite_existing=preview.task.overwrite_existing,
            ),
            "warnings": preview.warnings,
            "companion_deletions": preview.companion_deletions,
            "sidebar_tasks": runtime.overviews.list(),
        },
    )


@router.get("/tasks/{task_id}/cleanup", response_class=HTMLResponse)
def task_cleanup_preview(task_id: int, request: Request) -> Response:
    runtime = _runtime(request)
    try:
        preview = runtime.sync.preview_cleanup(task_id)
    except ValueError:
        return _redirect_with_notice(f"/tasks/{task_id}", "source_restored")
    rendered_plan = plan_response(preview.plan)
    return templates.TemplateResponse(
        request,
        "task_cleanup.html",
        {
            "task": preview.task,
            "plan": rendered_plan,
            "plan_display": _plan_display(
                rendered_plan,
                preview.create_target_states,
                overwrite_existing=False,
            ),
            "companion_deletions": preview.companion_deletions,
            "sidebar_tasks": runtime.overviews.list(),
        },
    )


@router.post("/tasks/{task_id}/cleanup")
async def cleanup_task_targets(task_id: int, request: Request) -> RedirectResponse:
    runtime = _runtime(request)
    try:
        outcome = await runtime.scheduler.cleanup_now(task_id)
    except ValueError:
        return _redirect_with_notice(f"/tasks/{task_id}", "source_restored")
    except (FileSystemAdapterError, SyncExecutionError):
        return _redirect_with_notice(f"/tasks/{task_id}", "cleanup_failed")
    if not outcome.succeeded:
        return _redirect_with_notice(f"/tasks/{task_id}", "cleanup_failed")
    paused_schedule = False
    with suppress(ScheduleNotFoundError):
        status_info = await runtime.scheduler.status(task_id)
        if status_info.schedule.enabled:
            await runtime.scheduler.pause(task_id)
            paused_schedule = True
    return _redirect_with_notice(
        f"/tasks/{task_id}",
        "cleaned_paused" if paused_schedule else "cleaned",
    )


@router.post("/tasks/{task_id}/scan")
async def scan_task(task_id: int, request: Request) -> RedirectResponse:
    form = await request.form()
    target_url = _safe_return_url(form.get("next"), f"/tasks/{task_id}")
    try:
        outcome = await _runtime(request).scheduler.scan_now(task_id)
    except (FileSystemAdapterError, SyncExecutionError):
        return _redirect_with_notice(target_url, "scan_failed")
    notice_key = "scanned" if outcome.succeeded else "scan_failed"
    return _redirect_with_notice(target_url, notice_key)


@router.post("/tasks/{task_id}/schedule/start")
async def start_task(task_id: int, request: Request) -> RedirectResponse:
    form = await request.form()
    interval_seconds = _parse_int(form.get("interval_seconds"), "同步间隔", default=300)
    if interval_seconds < 1 or interval_seconds > _MAX_SCHEDULE_INTERVAL_SECONDS:
        raise ValueError(f"interval_seconds must be between 1 and {_MAX_SCHEDULE_INTERVAL_SECONDS}")
    await _runtime(request).scheduler.start(task_id, interval_seconds)
    return _redirect_with_notice(
        _safe_return_url(form.get("next"), f"/tasks/{task_id}"), "started"
    )


@router.post("/tasks/{task_id}/schedule/pause")
async def pause_task(task_id: int, request: Request) -> RedirectResponse:
    form = await request.form()
    await _runtime(request).scheduler.pause(task_id)
    return _redirect_with_notice(
        _safe_return_url(form.get("next"), f"/tasks/{task_id}"), "paused"
    )


@router.post("/tasks/{task_id}/delete")
async def delete_task(task_id: int, request: Request) -> RedirectResponse:
    runtime = _runtime(request)
    with suppress(ScheduleNotFoundError):
        await runtime.scheduler.pause(task_id)
    runtime.tasks.delete_task(task_id)
    return _redirect_with_notice("/", "deleted")


@router.get("/tasks/{task_id}/events")
async def task_events(task_id: int, request: Request) -> Response:
    runtime = _runtime(request)
    await asyncio.to_thread(runtime.tasks.get_task, task_id)

    active = int(getattr(request.app.state, "active_sse_streams", 0))
    if active >= _MAX_SSE_STREAMS:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"code": "too_many_streams", "message": "too many active event streams"},
        )
    request.app.state.active_sse_streams = active + 1

    async def events() -> AsyncIterator[str]:
        try:
            previous_status = ""
            previous_history = None
            previous_targets = None
            history_template = templates.env.get_template("run_history.html")
            targets_template = templates.env.get_template("managed_targets.html")
            heartbeat = 0
            while not await request.is_disconnected():
                try:
                    overview, history = await asyncio.to_thread(
                        lambda: (runtime.overviews.get(task_id), runtime.sync.get_history(task_id))
                    )
                except TaskNotFoundError:
                    yield "event: removed\ndata: {}\n\n"
                    return
                next_run_iso = (
                    _iso_utc(overview.schedule.next_run_at)
                    if overview.schedule
                    and overview.schedule.enabled
                    and overview.schedule.next_run_at
                    else None
                )
                latest_started_iso = (
                    _iso_utc(overview.latest_run.started_at)
                    if overview.latest_run
                    else None
                )
                status_payload = json.dumps(
                    {
                        "enabled": bool(
                            overview.schedule and overview.schedule.enabled
                        ),
                        "latest_run_id": (
                            overview.latest_run.id if overview.latest_run else None
                        ),
                        "latest_status": (
                            overview.latest_run.status.value
                            if overview.latest_run
                            else None
                        ),
                        "latest_started_at": latest_started_iso,
                        "managed_target_count": overview.managed_target_count,
                        "interval_seconds": (
                            overview.schedule.interval_seconds
                            if overview.schedule
                            else None
                        ),
                        "next_run_at": next_run_iso,
                    }
                )
                if status_payload != previous_status:
                    yield f"event: task\ndata: {status_payload}\n\n"
                    previous_status = status_payload
                if history != previous_history:
                    markup = history_template.render(history=history)
                    yield f"event: history\ndata: {json.dumps(markup)}\n\n"
                    previous_history = history
                if overview.managed_targets != previous_targets:
                    targets_markup = targets_template.render(
                        managed_targets=overview.managed_targets
                    )
                    yield f"event: targets\ndata: {json.dumps(targets_markup)}\n\n"
                    previous_targets = overview.managed_targets
                if heartbeat % 10 == 0:
                    yield ": keepalive\n\n"
                heartbeat += 1
                await asyncio.sleep(2)
        finally:
            current = int(getattr(request.app.state, "active_sse_streams", 1))
            request.app.state.active_sse_streams = max(0, current - 1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
