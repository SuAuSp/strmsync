"""Exercise the rendered dashboard using a real Chromium browser."""

import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from threading import Thread

import httpx
import pytest
import uvicorn

from strmsync.infrastructure.config import AppSettings, AuthSettings
from strmsync.infrastructure.filesystem import AllowedRoots
from strmsync.infrastructure.security import hash_password
from strmsync.web import create_app

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect, sync_playwright  # noqa: E402


@pytest.fixture
def dashboard(tmp_path: Path) -> Iterator[tuple[str, Path, Path]]:
    source = tmp_path / "downloads" / "Show"
    library = tmp_path / "library"
    source.mkdir(parents=True)
    library.mkdir()
    (source / "Show-01.mp4").touch()
    (source / "notes.nfo").touch()
    app = create_app(
        AppSettings(
            database_path=tmp_path / "test.sqlite3",
            allowed_roots=AllowedRoots((source.parent,), (library,)),
        )
    )
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    pytest.fail("Dashboard server did not start")
                time.sleep(0.02)
            yield url, source, library
        finally:
            server.should_exit = True
            thread.join(timeout=6)
            assert not thread.is_alive(), "Dashboard server did not shut down"


@pytest.fixture
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("STRMSYNC_TEST_CHROME"),
        )
        try:
            yield browser
        finally:
            browser.close()


def create_task(page: Page, url: str, source: Path, destination: Path) -> None:
    page.goto(url)
    page.get_by_role("link", name="创建任务", exact=True).last.click()
    page.get_by_label("任务标识").fill("show-s01")
    page.get_by_role("button", name="选择目录", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="downloads").click()
    dialog.get_by_role("button", name="Show").click()
    expect(dialog.locator("#directory-current")).to_have_text(str(source))
    dialog.get_by_role("button", name="选择当前目录").click()
    expect(page.locator("#source-root")).to_have_value(str(source))
    page.locator("#destination-root").fill(str(destination))
    expect(page.locator("#destination-status")).to_have_text("可在确认后创建")
    next_step = page.get_by_role("button", name="下一步")
    next_step.click()
    versions = page.locator(".version-group")
    editors = versions.first.locator("details.rule-editor")
    expect(editors.first).to_have_attribute("open", "")
    expect(editors.last).not_to_have_attribute("open", "")
    editors.last.locator("summary").click()
    expect(editors.last.locator(".rule-grid")).to_be_visible()
    editors.last.locator("summary").click()
    expect(editors.last.locator(".rule-grid")).not_to_be_visible()
    first_key = versions.first.locator('input[name^="version_key_"]').input_value()
    page.get_by_role("button", name="添加版本").click()
    expect(versions.last.locator('input[name="version_template_1"]')).to_have_value("S01E%02d")
    expect(versions.last.locator('input[name="version_priority_1"]')).to_have_value("100")
    versions.last.locator(":scope > .move-controls").get_by_role("button", name="上移").click()
    expect(versions.last.locator('input[name^="version_key_"]')).to_have_value(first_key)
    expect(versions.first.locator('input[name="version_template_0"]')).to_have_value("S01E%02d")
    versions.first.get_by_role("button", name="删除版本").click()
    rules = versions.first.locator(".rule-group")
    first_rule_key = rules.first.locator('input[name^="rule_key_"]').input_value()
    rules.last.get_by_role("button", name="上移").click()
    expect(rules.last.locator('input[name^="rule_key_"]')).to_have_value(first_rule_key)
    rules.last.get_by_role("button", name="上移").click()
    pattern = page.locator('[name="rule_pattern_0_0"]')
    pattern.fill("(")
    next_step.click()
    expect(page.locator("#step-error")).to_contain_text("invalid source_pattern")
    pattern.fill(r"Show-(\d+)\.mp4$")
    next_step.click()
    expect(page.get_by_role("heading", name="3. 路径映射与安全")).to_be_visible()
    next_step.click()
    page.get_by_role("button", name="生成 dry-run 预览").click()
    expect(page.locator(".preview-priority")).to_contain_text("创建")
    expect(page.locator(".preview-priority")).not_to_contain_text("冲突")
    footer = page.locator(".form-footer")
    expect(footer.get_by_role("button", name="上一步")).to_be_visible()
    expect(footer.get_by_role("button", name="确认创建任务")).to_be_visible()
    expect(page.get_by_text("S01E01.strm", exact=True)).to_be_visible()
    expect(page.get_by_text("Show-01.mp4", exact=True)).to_be_visible()
    page.get_by_text("1 条忽略记录", exact=True).click()
    expect(page.get_by_text("notes.nfo", exact=True)).to_be_visible()
    assert not destination.exists()
    assert httpx.get(url + "/api/tasks").json() == []
    page.get_by_role("checkbox", name="确认创建目标目录").check()
    page.get_by_role("button", name="确认创建任务").click()
    expect(page.get_by_role("heading", name="show-s01", exact=True)).to_be_visible()
    assert destination.is_dir()
    assert not (destination / "S01E01.strm").exists()


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "mobile"])
def test_create_preview_scan_pause_and_receive_live_logs(
    dashboard: tuple[str, Path, Path], browser: Browser, width: int
) -> None:
    url, source, library = dashboard
    destination = library / "Show"
    page = browser.new_page(viewport={"width": width, "height": 850})
    observer = browser.new_page()
    try:
        create_task(page, url, source, destination)
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        task_url = page.url
        observer.goto(task_url)
        expect(observer.locator("#live-status")).to_contain_text("已暂停")
        page.get_by_role("link", name="dry-run 预览").click()
        expect(page.get_by_text("S01E01.strm", exact=True)).to_be_visible()
        assert not (destination / "S01E01.strm").exists()
        page.get_by_role("link", name="返回任务详情").click()

        page.get_by_role("button", name="立即扫描").click()
        expect(observer.locator("#run-history")).to_contain_text("成功")
        expect(observer.locator("#managed-target-count")).to_have_text("1")
        observer.get_by_text("查看 1 条动作日志", exact=True).click()
        expect(observer.locator("#run-history").get_by_text("S01E01.strm")).to_be_visible()
        assert (destination / "S01E01.strm").is_file()
        assert observer.url == task_url

        page.get_by_role("button", name="启动调度").click()
        expect(observer.locator("#live-status")).to_contain_text("运行中")
        expect(observer.locator("#task-state-badge")).to_have_text("运行中")
        page.get_by_role("button", name="暂停调度").click()
        expect(observer.locator("#live-status")).to_contain_text("已暂停")
        expect(observer.locator("#task-state-badge")).to_have_text("已暂停")
        expect(page.get_by_role("button", name="启动调度")).to_be_visible()

        # Verify zero horizontal overflow across dashboard, preview, detail, and edit views.
        task_path = task_url.removeprefix(url)
        for path in ("/", task_path, f"{task_path}/preview", f"{task_path}/edit"):
            page.goto(url + path)
            assert page.evaluate("document.documentElement.scrollWidth") <= width, path
        if width <= 440:
            page.goto(url)
            page.locator('[data-view-mode="table"]').click()
            expect(page.locator("#task-table-wrap")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.locator('[data-view-mode="cards"]').click()
            expect(page.locator("#task-cards-wrap")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
    finally:
        observer.close()
        page.close()


def test_mobile_narrow_authenticated_pages_have_no_horizontal_overflow(
    tmp_path: Path, browser: Browser
) -> None:
    source = tmp_path / "downloads"
    library = tmp_path / "library"
    source.mkdir()
    library.mkdir()
    app = create_app(
        AppSettings(
            database_path=tmp_path / "auth-mobile.sqlite3",
            allowed_roots=AllowedRoots((source,), (library,)),
            auth=AuthSettings(
                username="administrator-mobile",
                password_hash=hash_password("secret-pass-123"),
                session_secret="mobile-test-secret",
                session_ttl_seconds=3600,
            ),
        )
    )
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        page = browser.new_page(viewport={"width": 360, "height": 740})
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    pytest.fail("Auth dashboard server did not start")
                time.sleep(0.02)

            page.goto(url + "/login")
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            page.get_by_label("用户名").fill("administrator-mobile")
            page.get_by_label("密码").fill("secret-pass-123")
            page.get_by_role("button", name="登录").click()
            expect(page.get_by_role("heading", name="任务总览")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360

            page.goto(url + "/account/password")
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
        finally:
            page.close()
            server.should_exit = True
            thread.join(timeout=6)
            assert not thread.is_alive()
