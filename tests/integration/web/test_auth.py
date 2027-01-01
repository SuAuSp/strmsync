"""HTTP integration tests for optional single-admin session authentication."""

import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from strmsync.infrastructure.config import AppSettings, AuthSettings
from strmsync.infrastructure.filesystem import AllowedRoots
from strmsync.infrastructure.security import SESSION_COOKIE_NAME, hash_password
from strmsync.web import create_app


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def protected_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    source = tmp_path / "source"
    destination = tmp_path / "library"
    source.mkdir()
    destination.mkdir()
    settings = AppSettings(
        database_path=tmp_path / "auth.sqlite3",
        allowed_roots=AllowedRoots((source,), (destination,)),
        auth=AuthSettings(
            username="admin",
            password_hash=hash_password("correct-horse-battery"),
            session_secret="test-session-secret",
            session_ttl_seconds=3600,
        ),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            yield client


@pytest.mark.anyio
async def test_unauthenticated_requests_are_blocked_except_health_login_and_static(
    protected_client: httpx.AsyncClient,
) -> None:
    assert (await protected_client.get("/health")).status_code == 200
    assert (await protected_client.get("/static/app.css")).status_code == 200

    api_resp = await protected_client.get("/api/tasks")
    assert api_resp.status_code == 401
    assert api_resp.json()["code"] == "authentication_required"

    sse_resp = await protected_client.get("/tasks/1/events")
    assert sse_resp.status_code == 401

    home_resp = await protected_client.get("/", follow_redirects=False)
    assert home_resp.status_code == 303
    assert home_resp.headers["location"] == "/login"

    deep_resp = await protected_client.get("/tasks/new", follow_redirects=False)
    assert deep_resp.status_code == 303
    assert deep_resp.headers["location"] == "/login?next=/tasks/new"

    login_page = await protected_client.get("/login")
    assert login_page.status_code == 200
    assert "请使用管理员账号登录管理面板" in login_page.text


@pytest.mark.anyio
async def test_login_flow_logout_and_open_redirect_protection(
    protected_client: httpx.AsyncClient,
) -> None:
    wrong = await protected_client.post(
        "/login",
        data={"username": "admin", "password": "wrong", "next": "/tasks/new"},
        follow_redirects=False,
    )
    assert wrong.status_code == 401
    assert "用户名或密码错误" in wrong.text

    # Open redirect attempt is ignored and falls back to "/".
    success = await protected_client.post(
        "/login",
        data={
            "username": "admin",
            "password": "correct-horse-battery",
            "next": "https://evil.example/steal",
        },
        follow_redirects=False,
    )
    assert success.status_code == 303
    assert success.headers["location"] == "/"
    assert SESSION_COOKIE_NAME in protected_client.cookies

    home = await protected_client.get("/")
    assert home.status_code == 200
    assert "任务总览" in home.text
    assert 'action="/logout"' in home.text
    assert ">admin<" in home.text

    api_ok = await protected_client.get("/api/tasks")
    assert api_ok.status_code == 200
    assert api_ok.json() == []

    logged_out = await protected_client.post("/logout", follow_redirects=False)
    assert logged_out.status_code == 303
    assert logged_out.headers["location"] == "/login"

    after_logout_login = await protected_client.get("/login")
    assert "已退出登录" in after_logout_login.text
    assert (await protected_client.get("/api/tasks")).status_code == 401


@pytest.mark.anyio
async def test_login_rate_limiting_blocks_repeated_failures(
    protected_client: httpx.AsyncClient,
) -> None:
    for _ in range(5):
        resp = await protected_client.post(
            "/login",
            data={"username": "admin", "password": "bad"},
            follow_redirects=False,
        )
        assert resp.status_code == 401

    locked = await protected_client.post(
        "/login",
        data={"username": "admin", "password": "correct-horse-battery"},
        follow_redirects=False,
    )
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers
    assert "登录尝试过于频繁" in locked.text


@pytest.mark.anyio
async def test_first_run_random_password_logged_once_and_forces_password_change(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "library"
    source.mkdir()
    destination.mkdir()
    settings = AppSettings(
        database_path=tmp_path / "managed-auth.sqlite3",
        allowed_roots=AllowedRoots((source,), (destination,)),
        auth=AuthSettings(username="admin"),
    )

    caplog.set_level(logging.WARNING, logger="strmsync.auth")
    app1 = create_app(settings)
    async with app1.router.lifespan_context(app1):
        match = re.search(r"临时密码:\s*(\S+)", caplog.text)
        assert match is not None, caplog.text
        temp_password = match.group(1)

        transport = httpx.ASGITransport(app=app1)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            login = await client.post(
                "/login",
                data={"username": "admin", "password": temp_password},
                follow_redirects=False,
            )
            assert login.status_code == 303
            assert login.headers["location"] == "/account/password"
            old_cookie = client.cookies[SESSION_COOKIE_NAME]

            # Dashboard and API remain blocked until password is changed.
            home_blocked = await client.get("/", follow_redirects=False)
            assert home_blocked.status_code == 303
            assert home_blocked.headers["location"] == "/account/password"

            api_blocked = await client.get("/api/tasks")
            assert api_blocked.status_code == 403
            assert api_blocked.json()["code"] == "password_change_required"

            page = await client.get("/account/password")
            assert page.status_code == 200
            assert "修改初始密码" in page.text

            too_short = await client.post(
                "/account/password",
                data={
                    "username": "admin",
                    "current_password": temp_password,
                    "new_password": "123",
                    "confirm_password": "123",
                },
            )
            assert too_short.status_code == 400
            assert "至少需要 8 位" in too_short.text

            changed = await client.post(
                "/account/password",
                data={
                    "username": "admin",
                    "current_password": temp_password,
                    "new_password": "NewStrongPassword!99",
                    "confirm_password": "NewStrongPassword!99",
                },
                follow_redirects=False,
            )
            assert changed.status_code == 303
            assert changed.headers["location"] == "/"

            home_ok = await client.get("/")
            assert home_ok.status_code == 200
            assert "密码已更新" in home_ok.text
            assert 'href="/account/password"' in home_ok.text
            assert (await client.get("/api/tasks")).status_code == 200

            # Previously issued session cookie from before password change is invalid.
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                cookies={SESSION_COOKIE_NAME: old_cookie},
            ) as stale_client:
                assert (await stale_client.get("/api/tasks")).status_code == 401

    # Second startup against the same database must NOT log any password again.
    caplog.clear()
    app2 = create_app(settings)
    async with app2.router.lifespan_context(app2):
        assert "临时密码" not in caplog.text
        transport2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(
            transport=transport2, base_url="http://testserver"
        ) as client2:
            login2 = await client2.post(
                "/login",
                data={"username": "admin", "password": "NewStrongPassword!99"},
                follow_redirects=False,
            )
            assert login2.status_code == 303
            assert login2.headers["location"] == "/"


@pytest.mark.anyio
async def test_logout_revokes_session_token_against_replay(
    protected_client: httpx.AsyncClient,
) -> None:
    login = await protected_client.post(
        "/login",
        data={"username": "admin", "password": "correct-horse-battery"},
        follow_redirects=False,
    )
    assert login.status_code == 303
    stolen_cookie = protected_client.cookies[SESSION_COOKIE_NAME]

    logout = await protected_client.post("/logout", follow_redirects=False)
    assert logout.status_code == 303

    # Replaying the pre-logout session token must be rejected immediately.
    replay = await protected_client.get(
        "/api/tasks",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={stolen_cookie}"},
    )
    assert replay.status_code == 401


@pytest.mark.anyio
async def test_csrf_same_origin_enforcement_and_security_headers(
    protected_client: httpx.AsyncClient,
) -> None:
    resp = await protected_client.get("/login")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "same-origin"
    csp = resp.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp

    cross_site_api = await protected_client.post(
        "/api/tasks",
        json={},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site_api.status_code == 403
    assert cross_site_api.json()["code"] == "csrf_rejected"

    sibling_subdomain_form = await protected_client.post(
        "/logout",
        headers={
            "Origin": "http://other.testserver",
            "Sec-Fetch-Site": "same-site",
            "Accept": "text/html",
        },
        follow_redirects=False,
    )
    assert sibling_subdomain_form.status_code == 403
    assert "请求来源不受信任" in sibling_subdomain_form.text

    same_origin_login = await protected_client.post(
        "/login",
        data={"username": "admin", "password": "correct-horse-battery"},
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert same_origin_login.status_code == 303
