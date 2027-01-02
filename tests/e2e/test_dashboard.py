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
            expect(page.locator("#toolbar-controls")).not_to_be_visible()
            page.locator("#toolbar-toggle").click()
            expect(page.locator("#toolbar-controls")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.locator('[data-view-mode="table"]').click()
            expect(page.locator("#task-table-wrap")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.locator('[data-view-mode="cards"]').click()
            expect(page.locator("#task-cards-wrap")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.locator("#toolbar-toggle").click()
            expect(page.locator("#toolbar-controls")).not_to_be_visible()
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


def test_dashboard_sort_modes_direction_toggle_and_persistence(
    dashboard: tuple[str, Path, Path], browser: Browser
) -> None:
    url, source, library = dashboard

    def task_body(task_key: str, *, last_episode: int | None = None) -> dict[str, object]:
        dest = library / task_key
        dest.mkdir(parents=True, exist_ok=True)
        return {
            "task_key": task_key,
            "source_root": str(source),
            "destination_root": str(dest),
            "first_episode": 1,
            "last_episode": last_episode,
            "create_destination_if_missing": True,
            "rules": [
                {
                    "rule_key": "mp4",
                    "source_pattern": r"Show-(\d+)\.mp4$",
                    "output_kind": "strm",
                    "target_suffix": ".strm",
                    "destination_template": "S01E%02d",
                    "episode_offset": 0,
                    "priority": 100,
                }
            ],
            "path_mappings": [],
            "confirmed": True,
        }

    def create_via_api(task_key: str) -> int:
        response = httpx.post(f"{url}/api/tasks", json=task_body(task_key))
        assert response.status_code == 201, response.text
        return int(response.json()["id"])

    first_id = create_via_api("葬送的芙莉莲-S01")
    time.sleep(0.05)
    second_id = create_via_api("JOJO的奇妙冒险-S02")
    time.sleep(0.05)
    third_id = create_via_api("阿尔法-S01")

    # Start schedule on the oldest task so status-priority puts it first.
    start_resp = httpx.post(
        f"{url}/api/tasks/{first_id}/schedule/start", json={"interval_seconds": 300}
    )
    assert start_resp.status_code == 200

    # Update the middle task so its updated_at is newest.
    time.sleep(0.05)
    upd_resp = httpx.put(
        f"{url}/api/tasks/{second_id}",
        json=task_body("JOJO的奇妙冒险-S02", last_episode=24),
    )
    assert upd_resp.status_code == 200, upd_resp.text

    page = browser.new_page(viewport={"width": 1280, "height": 850})
    try:
        page.goto(url)
        def card_names() -> list[str | None]:
            return [
                el.get_attribute("data-name")
                for el in page.locator("#task-grid > [data-task-card]").all()
            ]

        def row_names() -> list[str | None]:
            return [
                el.get_attribute("data-name")
                for el in page.locator("#task-table-wrap tbody > [data-task-row]").all()
            ]

        def choose_sort(value: str) -> None:
            page.locator("#task-sort-trigger").click()
            page.locator(f'[data-sort-option="{value}"]').click()

        # Default: priority ON (running first) + updated desc (second_id before third_id)
        assert page.locator("#task-sort-priority").get_attribute("aria-pressed") == "true"
        assert card_names() == ["葬送的芙莉莲-S01", "JOJO的奇妙冒险-S02", "阿尔法-S01"]
        assert row_names() == card_names()

        # Priority ON + created desc: running stays first, paused tasks sort by created desc
        choose_sort("created")
        assert card_names() == ["葬送的芙莉莲-S01", "阿尔法-S01", "JOJO的奇妙冒险-S02"]
        assert row_names() == card_names()
        # Toggle created asc while priority stays ON: running first, then paused oldest->newest
        page.locator("#task-sort-dir").click()
        assert card_names() == ["葬送的芙莉莲-S01", "JOJO的奇妙冒险-S02", "阿尔法-S01"]

        # Turn priority OFF: pure created asc, then toggle desc
        page.locator("#task-sort-priority").click()
        assert page.locator("#task-sort-priority").get_attribute("aria-pressed") == "false"
        assert card_names() == ["葬送的芙莉莲-S01", "JOJO的奇妙冒险-S02", "阿尔法-S01"]
        page.locator("#task-sort-dir").click()
        assert card_names() == ["阿尔法-S01", "JOJO的奇妙冒险-S02", "葬送的芙莉莲-S01"]
        assert row_names() == card_names()

        # Pure updated desc (second_id was updated last), then toggle asc
        choose_sort("updated")
        assert card_names()[0] == "JOJO的奇妙冒险-S02"
        page.locator("#task-sort-dir").click()
        assert card_names()[-1] == "JOJO的奇妙冒险-S02"

        # Pure name asc / desc and verify persistence across reload + sidebar sync
        choose_sort("name")
        asc_names = card_names()
        page.locator("#task-sort-dir").click()
        desc_names = card_names()
        assert desc_names == list(reversed(asc_names))

        page.reload()
        assert page.locator("#task-sort-priority").get_attribute("aria-pressed") == "false"
        assert page.locator("#task-sort-trigger").get_attribute("data-sort-value") == "name"
        assert page.locator("#task-sort-dir").get_attribute("data-sort-dir") == "desc"
        assert card_names() == desc_names

        page.goto(f"{url}/tasks/{third_id}")
        sidebar_names = [
            el.get_attribute("data-name")
            for el in page.locator(".sidebar-list > .sidebar-task").all()
        ]
        assert sidebar_names == desc_names

        # Check narrow mobile width popover open/reset/outside-close & zero overflow
        page.set_viewport_size({"width": 360, "height": 740})
        page.goto(url)
        expect(page.locator("#toolbar-controls")).not_to_be_visible()
        expect(page.locator("#toolbar-toggle")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= 360
        page.locator("#toolbar-toggle").click()
        expect(page.locator("#toolbar-controls")).to_be_visible()
        expect(page.locator("#toolbar-reset")).to_be_visible()
        toggle_box = page.locator("#toolbar-toggle").bounding_box()
        popover_box = page.locator("#toolbar-controls").bounding_box()
        assert toggle_box is not None and popover_box is not None
        toggle_right = toggle_box["x"] + toggle_box["width"]
        popover_right = popover_box["x"] + popover_box["width"]
        assert abs(popover_right - toggle_right) <= 1.5
        assert 0 <= popover_box["y"] - (toggle_box["y"] + toggle_box["height"]) <= 8
        assert page.evaluate("document.documentElement.scrollWidth") <= 360
        page.locator("#toolbar-reset").click()
        expect(page.locator("#toolbar-reset")).not_to_be_visible()
        assert page.locator("#task-sort-priority").get_attribute("aria-pressed") == "true"
        assert page.locator("#task-sort-trigger").get_attribute("data-sort-value") == "updated"
        assert page.locator("#task-sort-dir").get_attribute("data-sort-dir") == "desc"
        page.keyboard.press("Escape")
        expect(page.locator("#toolbar-controls")).not_to_be_visible()
    finally:
        page.close()


def test_pjax_navigation_and_async_actions_avoid_full_page_reload(
    dashboard: tuple[str, Path, Path], browser: Browser
) -> None:
    url, source, library = dashboard

    def create_via_api(task_key: str) -> int:
        dest = library / task_key
        dest.mkdir(parents=True, exist_ok=True)
        payload = {
            "task_key": task_key,
            "source_root": str(source),
            "destination_root": str(dest),
            "first_episode": 1,
            "create_destination_if_missing": True,
            "rules": [
                {
                    "rule_key": "mp4",
                    "source_pattern": r"Show-(\d+)\.mp4$",
                    "output_kind": "strm",
                    "target_suffix": ".strm",
                    "destination_template": "S01E%02d",
                    "episode_offset": 0,
                    "priority": 100,
                }
            ],
            "path_mappings": [],
            "confirmed": True,
        }
        response = httpx.post(f"{url}/api/tasks", json=payload)
        assert response.status_code == 201, response.text
        return int(response.json()["id"])

    first_id = create_via_api("无刷新任务-S01")
    second_id = create_via_api("无刷新任务-S02")

    page = browser.new_page(viewport={"width": 1280, "height": 850})
    try:
        page.goto(url)
        page.evaluate(
            """() => {
                window.__noReloadToken = 'alive';
                window.__pushLog = [];
                const origPush = history.pushState.bind(history);
                history.pushState = (state, unused, nextUrl) => {
                    window.__pushLog.push({
                        titleBeforePush: document.title,
                        nextUrl: String(nextUrl),
                    });
                    return origPush(state, unused, nextUrl);
                };
            }"""
        )

        # Dashboard search + in-place start/pause/scan without reload
        page.locator("#task-search").fill("S01")
        card = page.locator(f'[data-task-card][data-task-id="{first_id}"]')
        expect(card).to_be_visible()
        card.get_by_role("button", name="启动").click()
        expect(card.get_by_role("button", name="暂停")).to_be_visible()
        expect(page.locator("#toast-stack")).to_contain_text("定时调度已启动")
        assert page.evaluate("window.__noReloadToken") == "alive"
        assert page.locator("#task-search").input_value() == "S01"

        card.get_by_role("button", name="暂停").click()
        expect(card.get_by_role("button", name="启动")).to_be_visible()
        assert page.evaluate("window.__noReloadToken") == "alive"

        # PJAX card navigation to task detail without reload
        card.locator("h2 a").click()
        expect(page).to_have_url(f"{url}/tasks/{first_id}")
        expect(page.locator("h1")).to_have_text("无刷新任务-S01")
        assert page.title() == "无刷新任务-S01 · StrmSync"
        assert page.evaluate("window.__pushLog.at(-1)") == {
            "titleBeforePush": "StrmSync",
            "nextUrl": f"/tasks/{first_id}",
        }
        assert page.evaluate("window.__noReloadToken") == "alive"

        # Keep reference to sidebar DOM node to prove sidebar is preserved on task switch
        page.evaluate("window.__sidebarNode = document.querySelector('aside.sidebar')")

        # Detail in-place start, update interval, pause, scan without reload
        page.get_by_role("button", name="启动调度").click()
        expect(page.get_by_role("button", name="暂停调度")).to_be_visible()
        expect(page.locator("#task-state-badge")).to_have_text("运行中")
        assert page.evaluate("window.__noReloadToken") == "alive"

        page.locator('input[name="interval_seconds"]').fill("600")
        page.get_by_role("button", name="应用间隔").click()
        expect(page.locator("[data-schedule-interval] dd")).to_have_text("600 秒")
        assert page.evaluate("window.__noReloadToken") == "alive"

        page.get_by_role("button", name="暂停调度").click()
        expect(page.get_by_role("button", name="启动调度")).to_be_visible()
        assert page.evaluate("window.__noReloadToken") == "alive"

        page.get_by_role("button", name="立即扫描").click()
        expect(page.locator("#managed-target-count")).to_have_text("1")
        assert page.evaluate("window.__noReloadToken") == "alive"

        # Managed targets expand by default and toggle-all button collapses/expands them
        target_details = page.locator("#managed-targets details[data-target-key]").first
        expect(target_details).to_have_attribute("open", "")
        toggle_targets = page.locator("#toggle-all-targets")
        expect(toggle_targets).to_have_text("全部收起")
        toggle_targets.click()
        expect(target_details).not_to_have_attribute("open", "")
        expect(toggle_targets).to_have_text("全部展开")
        toggle_targets.click()
        expect(target_details).to_have_attribute("open", "")
        expect(toggle_targets).to_have_text("全部收起")

        # Switch task via sidebar without reload or replacing sidebar DOM
        page.locator(f'.sidebar-task[href="/tasks/{second_id}"]').click()
        expect(page).to_have_url(f"{url}/tasks/{second_id}")
        expect(page.locator("h1")).to_have_text("无刷新任务-S02")
        assert page.title() == "无刷新任务-S02 · StrmSync"
        assert page.evaluate("window.__pushLog.at(-1)") == {
            "titleBeforePush": "无刷新任务-S01 · StrmSync",
            "nextUrl": f"/tasks/{second_id}",
        }
        assert page.evaluate("window.__noReloadToken") == "alive"
        assert page.evaluate("document.querySelector('aside.sidebar') === window.__sidebarNode")

        # Browser back via popstate without reload
        page.go_back()
        expect(page).to_have_url(f"{url}/tasks/{first_id}")
        expect(page.locator("h1")).to_have_text("无刷新任务-S01")
        assert page.title() == "无刷新任务-S01 · StrmSync"
        assert page.evaluate("window.__noReloadToken") == "alive"

        # Desktop sidebar stays fixed below topbar and scrolls independently of detail content
        page.set_viewport_size({"width": 1280, "height": 520})
        for idx in range(3, 18):
            create_via_api(f"无刷新任务-S{idx:02d}")
        page.goto(f"{url}/tasks/{first_id}")
        before_sidebar = page.locator("aside.sidebar").bounding_box()
        assert before_sidebar is not None
        assert abs(before_sidebar["y"] - 54) <= 2

        scrolled_window = page.evaluate(
            "() => { window.scrollTo(0, 320); return window.scrollY; }"
        )
        assert scrolled_window > 0
        after_sidebar = page.locator("aside.sidebar").bounding_box()
        assert after_sidebar is not None
        assert abs(after_sidebar["y"] - 54) <= 2

        sidebar_scroll = page.evaluate(
            """() => {
                const list = document.querySelector('.sidebar-list');
                list.scrollTop = 180;
                return {
                    scrollTop: list.scrollTop,
                    scrollHeight: list.scrollHeight,
                    clientHeight: list.clientHeight,
                    windowY: window.scrollY,
                };
            }"""
        )
        assert sidebar_scroll["scrollHeight"] > sidebar_scroll["clientHeight"]
        assert sidebar_scroll["scrollTop"] > 0
        assert sidebar_scroll["windowY"] == scrolled_window

        # Touch mobile devices do not trigger sticky hover styles on task cards
        touch_context = browser.new_context(
            viewport={"width": 390, "height": 850},
            is_mobile=True,
            has_touch=True,
        )
        touch_page = touch_context.new_page()
        try:
            touch_page.goto(url)
            assert (
                touch_page.evaluate(
                    "() => window.matchMedia('(hover: hover) and (pointer: fine)').matches"
                )
                is False
            )
            card_style_js = (
                "el => ({ border: getComputedStyle(el).borderTopColor,"
                " shadow: getComputedStyle(el).boxShadow })"
            )
            touch_card = touch_page.locator("[data-task-card]").first
            before_style = touch_card.evaluate(card_style_js)
            touch_card.hover()
            after_style = touch_card.evaluate(card_style_js)
            assert after_style == before_style

            # Mobile directory picker keeps fixed spacing and left-aligns wrapped names
            long_dir = source.parent / (
                "SuperLongDirectoryNameWithoutSpaces-2026-Season01-VeryLongTitle-1080p"
            )
            long_dir.mkdir(exist_ok=True)
            touch_page.goto(f"{url}/tasks/new")
            touch_page.get_by_role("button", name="选择目录", exact=True).click()
            dialog = touch_page.get_by_role("dialog")
            dialog.get_by_role("button", name="downloads").click()
            dir_buttons = dialog.locator("#directory-list button")
            expect(dir_buttons).to_have_count(2)
            first_box = dir_buttons.nth(0).bounding_box()
            second_box = dir_buttons.nth(1).bounding_box()
            assert first_box is not None and second_box is not None
            assert 0 <= second_box["y"] - (first_box["y"] + first_box["height"]) <= 6
            assert (
                dir_buttons.nth(1).evaluate("el => getComputedStyle(el).textAlign")
                == "left"
            )
        finally:
            touch_page.close()
            touch_context.close()
    finally:
        page.close()
