"""FastAPI composition and HTTP routes."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from secrets import token_bytes
from typing import cast
from urllib.parse import quote

from fastapi import FastAPI, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from strmsync.application.ai_assist_service import DEFAULT_NAMING_PREFERENCES_TEMPLATE
from strmsync.application.exceptions import (
    AIAssistError,
    ApplicationError,
    ConfirmationRequiredError,
    TaskAlreadyExistsError,
    TaskNotFoundError,
    TaskPreparationError,
    UnsafeTaskUpdateError,
)
from strmsync.bootstrap import ApplicationRuntime, create_runtime
from strmsync.domain.exceptions import ConfigurationError
from strmsync.infrastructure.config import (
    AppSettings,
    ConfigurationFileError,
    load_app_settings,
)
from strmsync.infrastructure.filesystem import DirectoryScope
from strmsync.infrastructure.filesystem.exceptions import FileSystemAdapterError
from strmsync.infrastructure.security import (
    SESSION_COOKIE_NAME,
    SessionAuthManager,
    is_same_origin_request,
)
from strmsync.scheduler.exceptions import ScheduleNotFoundError, SchedulerError
from strmsync.web.mappers import (
    plan_response,
    preparation_response,
    run_response,
    schedule_response,
    task_response,
    to_draft,
    validation_response,
)
from strmsync.web.pages import render_error_page
from strmsync.web.pages import router as page_router
from strmsync.web.schemas import (
    AIDraftResponse,
    AIPreferencesRequest,
    AIPreferencesResponse,
    AIRuleDraftResponse,
    AIStatusResponse,
    AISuggestTaskRequest,
    AISuggestTaskResponse,
    AIVersionDraftResponse,
    DirectoryEntryResponse,
    DirectoryValidationRequest,
    ErrorResponse,
    PathMappingRequest,
    PathValidationResponse,
    PlanSummaryResponse,
    PreparationResponse,
    PreviewResponse,
    RuleTestRequest,
    RuleTestResponse,
    ScheduleResponse,
    ScheduleStartRequest,
    SyncResultResponse,
    SyncRunResponse,
    TaskDraftRequest,
    TaskMutationRequest,
    TaskResponse,
    TMDBSeasonResponse,
    TMDBShowDetailResponse,
    TMDBShowSummaryResponse,
)

RuntimeFactory = Callable[[AppSettings], ApplicationRuntime]
auth_logger = logging.getLogger("strmsync.auth")
web_logger = logging.getLogger("strmsync.web")
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _log_initial_admin_credentials(username: str, password: str) -> None:
    banner = (
        "\n============================================================\n"
        "StrmSync 首次启动已自动创建管理员账号（此临时密码仅显示一次）：\n"
        f"  用户名: {username}\n"
        f"  临时密码: {password}\n"
        "请登录后立即修改密码。\n"
        "============================================================"
    )
    auth_logger.disabled = False
    auth_logger.warning(banner)


def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"code": code, "message": message})


def _runtime(request: Request) -> ApplicationRuntime:
    return cast(ApplicationRuntime, request.app.state.runtime)


def create_app(
    settings: AppSettings | None = None,
    *,
    settings_path: Path | None = None,
    runtime_factory: RuntimeFactory = create_runtime,
) -> FastAPI:
    """Build an import-safe app; external resources are opened during lifespan."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved = settings
        if resolved is None:
            resolved = load_app_settings(settings_path)
        runtime = runtime_factory(resolved)
        app.state.runtime = runtime
        auth_manager: SessionAuthManager | None = None
        if resolved.auth is not None:
            if resolved.auth.password_hash is not None:
                auth_manager = SessionAuthManager(
                    username=resolved.auth.username,
                    password_hash=resolved.auth.password_hash,
                    session_secret=resolved.auth.session_secret,
                    session_ttl_seconds=resolved.auth.session_ttl_seconds,
                    cookie_secure=resolved.auth.cookie_secure,
                    must_change_password=False,
                    mutable=False,
                )
            else:
                boot = runtime.auth.ensure_admin(default_username=resolved.auth.username)
                if boot.generated_password is not None:
                    _log_initial_admin_credentials(
                        boot.account.username, boot.generated_password
                    )
                auth_manager = SessionAuthManager(
                    username=boot.account.username,
                    password_hash=boot.account.password_hash,
                    session_secret=resolved.auth.session_secret or boot.account.session_secret,
                    session_ttl_seconds=resolved.auth.session_ttl_seconds,
                    cookie_secure=resolved.auth.cookie_secure,
                    must_change_password=boot.account.must_change_password,
                    mutable=True,
                )
        else:
            auth_logger.warning(
                "StrmSync 正在无认证模式下运行；若通过公网或反向代理访问，"
                "请务必启用 STRMSYNC_AUTH_ENABLED=true。"
            )
        app.state.auth = auth_manager
        app.state.active_sse_streams = 0
        try:
            await runtime.scheduler.restore()
            yield
        finally:
            await runtime.aclose()

    app = FastAPI(
        title="StrmSync API",
        version="0.1.0",
        lifespan=lifespan,
        responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    )
    app.state.preview_key = token_bytes(32)
    app.state.auth = None
    app.state.active_sse_streams = 0
    app.mount(
        "/static",
        StaticFiles(directory=Path(__file__).with_name("static")),
        name="static",
    )
    app.include_router(page_router)

    @app.middleware("http")
    async def enforce_authentication(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method in _UNSAFE_METHODS and not is_same_origin_request(
            request.headers, request.headers.get("host")
        ):
            accept = request.headers.get("accept", "")
            if request.url.path.startswith("/api/") or "application/json" in accept:
                return _error(
                    "csrf_rejected",
                    "cross-origin request rejected",
                    status.HTTP_403_FORBIDDEN,
                )
            return render_error_page(
                request,
                status_code=status.HTTP_403_FORBIDDEN,
                title="请求来源不受信任",
                message="已拦截跨站或跨子域提交请求，请刷新页面后重试。",
            )

        auth = cast(SessionAuthManager | None, getattr(request.app.state, "auth", None))
        if auth is None:
            request.state.auth_user = None
            request.state.auth_mutable = False
            request.state.must_change_password = False
            return await call_next(request)

        path = request.url.path
        user = auth.authenticate(request.cookies.get(SESSION_COOKIE_NAME))
        request.state.auth_user = user
        request.state.auth_mutable = auth.mutable
        request.state.must_change_password = auth.must_change_password

        if path in {"/health", "/login", "/logout", "/favicon.ico"} or path.startswith("/static/"):
            return await call_next(request)
        if user is not None:
            if auth.must_change_password and path != "/account/password":
                accept = request.headers.get("accept", "")
                if (
                    path.startswith("/api/")
                    or path.endswith("/events")
                    or "application/json" in accept
                ):
                    return _error(
                        "password_change_required",
                        "password change required before accessing this resource",
                        status.HTTP_403_FORBIDDEN,
                    )
                return RedirectResponse(
                    "/account/password", status_code=status.HTTP_303_SEE_OTHER
                )
            return await call_next(request)

        accept = request.headers.get("accept", "")
        if (
            path.startswith("/api/")
            or path.endswith("/events")
            or "application/json" in accept
        ):
            return _error(
                "authentication_required",
                "authentication required",
                status.HTTP_401_UNAUTHORIZED,
            )
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        login_url = f"/login?next={quote(target, safe='/?=&')}" if target != "/" else "/login"
        return RedirectResponse(login_url, status_code=status.HTTP_303_SEE_OTHER)

    @app.middleware("http")
    async def apply_security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.path not in {"/docs", "/redoc"}:
            response.headers.setdefault("Content-Security-Policy", _CSP_HEADER)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        return _error("request_validation_error", str(error), status.HTTP_422_UNPROCESSABLE_ENTITY)

    def _prefers_html(request: Request) -> bool:
        if request.url.path.startswith("/api/"):
            return False
        accept = request.headers.get("accept", "")
        return "application/json" not in accept

    @app.exception_handler(TaskNotFoundError)
    async def task_not_found(request: Request, error: TaskNotFoundError) -> Response:
        if _prefers_html(request):
            return render_error_page(
                request,
                status_code=status.HTTP_404_NOT_FOUND,
                title="任务不存在",
                message="找不到对应的同步任务，可能已被删除或链接有误。",
            )
        return _error("task_not_found", str(error), status.HTTP_404_NOT_FOUND)

    @app.exception_handler(ScheduleNotFoundError)
    async def schedule_not_found(_request: Request, error: ScheduleNotFoundError) -> JSONResponse:
        return _error("schedule_not_found", str(error), status.HTTP_404_NOT_FOUND)

    @app.exception_handler(TaskAlreadyExistsError)
    async def duplicate_task(_request: Request, error: TaskAlreadyExistsError) -> JSONResponse:
        return _error("task_already_exists", str(error), status.HTTP_409_CONFLICT)

    @app.exception_handler(ConfirmationRequiredError)
    async def confirmation_required(
        _request: Request, error: ConfirmationRequiredError
    ) -> JSONResponse:
        return _error("confirmation_required", str(error), status.HTTP_409_CONFLICT)

    @app.exception_handler(UnsafeTaskUpdateError)
    async def unsafe_update(_request: Request, error: UnsafeTaskUpdateError) -> JSONResponse:
        return _error("unsafe_task_update", str(error), status.HTTP_409_CONFLICT)

    @app.exception_handler(TaskPreparationError)
    async def preparation_failed(_request: Request, error: TaskPreparationError) -> JSONResponse:
        return _error("task_preparation_failed", str(error), status.HTTP_409_CONFLICT)

    @app.exception_handler(ConfigurationError)
    @app.exception_handler(ConfigurationFileError)
    @app.exception_handler(FileSystemAdapterError)
    @app.exception_handler(ValueError)
    async def bad_request(_request: Request, error: Exception) -> JSONResponse:
        return _error("invalid_request", str(error), status.HTTP_400_BAD_REQUEST)

    @app.exception_handler(AIAssistError)
    async def handle_ai_assist_error(
        request: Request, exc: AIAssistError
    ) -> JSONResponse:
        return _error("ai_assist_error", str(exc), status.HTTP_400_BAD_REQUEST)

    @app.exception_handler(ApplicationError)
    @app.exception_handler(SchedulerError)
    async def service_error(request: Request, error: Exception) -> JSONResponse:
        web_logger.exception("Unhandled service error on %s %s", request.method, request.url.path)
        return _error(
            "service_error", "internal server error", status.HTTP_500_INTERNAL_SERVER_ERROR
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/tasks", response_model=list[TaskResponse])
    def list_tasks(request: Request) -> list[TaskResponse]:
        return [task_response(item) for item in _runtime(request).tasks.list_tasks()]

    @app.get("/api/tasks/{task_id}", response_model=TaskResponse)
    def get_task(task_id: int, request: Request) -> TaskResponse:
        return task_response(_runtime(request).tasks.get_task(task_id))

    @app.post("/api/tasks/prepare", response_model=PreparationResponse)
    def prepare_task(
        payload: TaskDraftRequest, request: Request
    ) -> PreparationResponse:
        return preparation_response(_runtime(request).tasks.prepare_create(to_draft(payload)))

    @app.post("/api/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
    def create_task(payload: TaskMutationRequest, request: Request) -> TaskResponse:
        task = _runtime(request).tasks.create_task(
            to_draft(payload),
            confirmed=payload.confirmed,
            confirm_destination_creation=payload.confirm_destination_creation,
        )
        return task_response(task)

    @app.post("/api/tasks/{task_id}/prepare-update", response_model=PreparationResponse)
    def prepare_update(
        task_id: int, payload: TaskDraftRequest, request: Request
    ) -> PreparationResponse:
        value = _runtime(request).tasks.prepare_update(task_id, to_draft(payload))
        return preparation_response(value)

    @app.put("/api/tasks/{task_id}", response_model=TaskResponse)
    def update_task(
        task_id: int, payload: TaskMutationRequest, request: Request
    ) -> TaskResponse:
        task = _runtime(request).tasks.update_task(
            task_id,
            to_draft(payload),
            confirmed=payload.confirmed,
            confirm_destination_creation=payload.confirm_destination_creation,
        )
        return task_response(task)

    @app.delete("/api/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_task(task_id: int, request: Request) -> None:
        runtime = _runtime(request)
        with suppress(ScheduleNotFoundError):
            await runtime.scheduler.pause(task_id)
        runtime.tasks.delete_task(task_id)

    @app.get("/api/directories", response_model=list[DirectoryEntryResponse])
    def browse_directories(
        request: Request, scope: DirectoryScope, path: str | None = Query(default=None)
    ) -> list[DirectoryEntryResponse]:
        service = _runtime(request).directories
        entries = service.roots(scope) if path is None else service.browse(scope, Path(path))
        return [
            DirectoryEntryResponse(
                name=item.name, path=str(item.path),
                readable=item.readable, writable=item.writable,
            )
            for item in entries
        ]

    @app.post("/api/directories/validate", response_model=PathValidationResponse)
    def validate_directory(
        payload: DirectoryValidationRequest, request: Request
    ) -> PathValidationResponse:
        service = _runtime(request).directories
        value = (
            service.validate_source(Path(payload.path))
            if payload.scope is DirectoryScope.SOURCE
            else service.validate_destination(Path(payload.path))
        )
        return validation_response(value)

    @app.post("/api/rules/test", response_model=RuleTestResponse)
    def test_rule(payload: RuleTestRequest, request: Request) -> RuleTestResponse:
        result = _runtime(request).rules.test(
            payload.pattern, payload.filename, episode_offset=payload.episode_offset
        )
        return RuleTestResponse(matched=result.matched, episode=result.episode, error=result.error)

    @app.post("/api/tasks/{task_id}/preview", response_model=PreviewResponse)
    def preview(task_id: int, request: Request) -> PreviewResponse:
        value = _runtime(request).sync.preview(task_id)
        return PreviewResponse(
            task=task_response(value.task),
            plan=plan_response(value.plan),
            warnings=list(value.warnings),
            companion_deletions=list(value.companion_deletions),
        )

    @app.post("/api/tasks/{task_id}/scan", response_model=SyncResultResponse)
    async def scan(task_id: int, request: Request) -> SyncResultResponse:
        value = await _runtime(request).scheduler.scan_now(task_id)
        return SyncResultResponse(
            task=task_response(value.task), run_id=value.run_id, status=value.status,
            plan=plan_response(value.plan), succeeded=value.succeeded,
        )

    @app.post("/api/tasks/{task_id}/cleanup/preview", response_model=PreviewResponse)
    def preview_cleanup(task_id: int, request: Request) -> PreviewResponse:
        value = _runtime(request).sync.preview_cleanup(task_id)
        return PreviewResponse(
            task=task_response(value.task),
            plan=plan_response(value.plan),
            warnings=list(value.warnings),
            companion_deletions=list(value.companion_deletions),
        )

    @app.post("/api/tasks/{task_id}/cleanup", response_model=SyncResultResponse)
    async def cleanup_task(task_id: int, request: Request) -> SyncResultResponse:
        runtime = _runtime(request)
        value = await runtime.scheduler.cleanup_now(task_id)
        if value.succeeded:
            with suppress(ScheduleNotFoundError):
                status_info = await runtime.scheduler.status(task_id)
                if status_info.schedule.enabled:
                    await runtime.scheduler.pause(task_id)
        return SyncResultResponse(
            task=task_response(value.task), run_id=value.run_id, status=value.status,
            plan=plan_response(value.plan), succeeded=value.succeeded,
        )

    @app.get("/api/tasks/{task_id}/logs", response_model=list[SyncRunResponse])
    def logs(
        task_id: int, request: Request, limit: int = Query(default=50, ge=1, le=200)
    ) -> list[SyncRunResponse]:
        values = _runtime(request).sync.get_history(task_id, limit=limit)
        return [run_response(item) for item in values]

    @app.post("/api/tasks/{task_id}/schedule/start", response_model=ScheduleResponse)
    async def start_schedule(
        task_id: int, payload: ScheduleStartRequest, request: Request
    ) -> ScheduleResponse:
        runtime = _runtime(request)
        await runtime.scheduler.start(task_id, payload.interval_seconds)
        return schedule_response(await runtime.scheduler.status(task_id))

    @app.post("/api/tasks/{task_id}/schedule/pause", response_model=ScheduleResponse)
    async def pause_schedule(task_id: int, request: Request) -> ScheduleResponse:
        runtime = _runtime(request)
        await runtime.scheduler.pause(task_id)
        return schedule_response(await runtime.scheduler.status(task_id))

    @app.get("/api/tasks/{task_id}/schedule", response_model=ScheduleResponse)
    async def schedule_status(task_id: int, request: Request) -> ScheduleResponse:
        return schedule_response(await _runtime(request).scheduler.status(task_id))

    @app.get("/api/ai/status", response_model=AIStatusResponse)
    def ai_status(request: Request) -> AIStatusResponse:
        ai = _runtime(request).ai_assist
        return AIStatusResponse(
            ai_enabled=ai.ai_enabled,
            tmdb_enabled=ai.tmdb_enabled,
            model=ai.model_name,
            preferences=ai.get_preferences(),
            default_preferences_template=DEFAULT_NAMING_PREFERENCES_TEMPLATE,
        )

    @app.put("/api/ai/preferences", response_model=AIPreferencesResponse)
    def update_ai_preferences(
        payload: AIPreferencesRequest, request: Request
    ) -> AIPreferencesResponse:
        saved = _runtime(request).ai_assist.save_preferences(payload.naming_preferences)
        return AIPreferencesResponse(naming_preferences=saved.naming_preferences)

    @app.post("/api/ai/summarize-preferences", response_model=AIPreferencesResponse)
    def summarize_ai_preferences(request: Request) -> AIPreferencesResponse:
        summary = _runtime(request).ai_assist.summarize_preferences()
        return AIPreferencesResponse(naming_preferences=summary)

    @app.post("/api/ai/suggest-task", response_model=AISuggestTaskResponse)
    def suggest_task(
        payload: AISuggestTaskRequest, request: Request
    ) -> AISuggestTaskResponse:
        ai = _runtime(request).ai_assist
        dest = (
            Path(payload.destination_root)
            if payload.destination_root and payload.destination_root.strip()
            else None
        )
        suggestion = ai.suggest_task_draft(
            Path(payload.source_root),
            destination_root=dest,
            user_hint=payload.user_hint,
            tmdb_id=payload.tmdb_id,
        )
        draft = suggestion.draft
        return AISuggestTaskResponse(
            draft=AIDraftResponse(
                task_key=draft.task_key,
                source_root=draft.source_root,
                destination_root=draft.destination_root,
                first_episode=draft.first_episode,
                last_episode=draft.last_episode,
                create_destination_if_missing=draft.create_destination_if_missing,
                overwrite_existing=draft.overwrite_existing,
                companion_cleanup_suffixes=list(draft.companion_cleanup_suffixes),
                path_mappings=[
                    PathMappingRequest(
                        source_prefix=m.source_prefix,
                        media_prefix=m.media_prefix,
                    )
                    for m in draft.path_mappings
                ],
                versions=[
                    AIVersionDraftResponse(
                        destination_template=v.destination_template,
                        priority=v.priority,
                        rules=[
                            AIRuleDraftResponse(
                                source_pattern=r.source_pattern,
                                output_kind=r.output_kind,
                                target_suffix=r.target_suffix,
                                episode_offset=r.episode_offset,
                            )
                            for r in v.rules
                        ],
                    )
                    for v in draft.versions
                ],
            ),
            reasoning=suggestion.reasoning,
            plan_summary=(
                PlanSummaryResponse(
                    create_count=suggestion.plan_summary.create_count,
                    update_count=suggestion.plan_summary.update_count,
                    fallback_count=suggestion.plan_summary.fallback_count,
                    delete_count=suggestion.plan_summary.delete_count,
                    history_removal_count=suggestion.plan_summary.history_removal_count,
                    ignored_count=suggestion.plan_summary.ignored_count,
                    conflict_count=suggestion.plan_summary.conflict_count,
                )
                if suggestion.plan_summary is not None
                else None
            ),
            validation_warnings=list(suggestion.validation_warnings),
            tmdb_selected=(
                TMDBShowDetailResponse(
                    id=suggestion.tmdb_selected.id,
                    name=suggestion.tmdb_selected.name,
                    original_name=suggestion.tmdb_selected.original_name,
                    first_air_date=suggestion.tmdb_selected.first_air_date,
                    year=suggestion.tmdb_selected.year,
                    seasons=[
                        TMDBSeasonResponse(
                            season_number=s.season_number,
                            name=s.name,
                            episode_count=s.episode_count,
                            air_date=s.air_date,
                        )
                        for s in suggestion.tmdb_selected.seasons
                    ],
                )
                if suggestion.tmdb_selected is not None
                else None
            ),
            tmdb_candidates=[
                TMDBShowSummaryResponse(
                    id=c.id,
                    name=c.name,
                    original_name=c.original_name,
                    first_air_date=c.first_air_date,
                    year=c.year,
                )
                for c in suggestion.tmdb_candidates
            ],
            reused_existing_directory=suggestion.reused_existing_directory,
            reused_match_reason=suggestion.reused_match_reason,
        )

    return app
