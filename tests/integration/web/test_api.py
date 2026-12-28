"""End-to-end HTTP tests using temporary media roots only."""

import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import cast

import httpx
import pytest

from strmsync.infrastructure.config import AppSettings
from strmsync.infrastructure.filesystem import AllowedRoots
from strmsync.web import create_app


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, Path, Path, Path]]:
    source = tmp_path / "source"
    destination_root = tmp_path / "library"
    destination = destination_root / "Show"
    source.mkdir()
    destination.mkdir(parents=True)
    settings = AppSettings(
        database_path=tmp_path / "api.sqlite3",
        allowed_roots=AllowedRoots((source,), (destination_root,)),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            yield client, source, destination, destination_root


def task_payload(source: Path, destination: Path, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "task_key": "show-s01",
        "source_root": str(source),
        "destination_root": str(destination),
        "rules": [
            {
                "rule_key": "video",
                "source_pattern": r"Show \[(\d{2})\].*\.mp4$",
                "output_kind": "strm",
                "target_suffix": ".strm",
                "destination_template": "S01E%02d",
            }
        ],
        "path_mappings": [
            {"source_prefix": str(source.parent), "media_prefix": "/videos"}
        ],
    }
    payload.update(overrides)
    return payload


async def create_task(
    client: httpx.AsyncClient, source: Path, destination: Path
) -> dict[str, object]:
    response = await client.post(
        "/api/tasks", json={**task_payload(source, destination), "confirmed": True}
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, object], response.json())


def task_form_data(source: Path, destination: Path, **overrides: str) -> dict[str, str]:
    data = {
        "task_key": "form-show",
        "source_root": str(source),
        "destination_root": str(destination),
        "first_episode": "1",
        "last_episode": "",
        "version_key_0": "release-a",
        "version_template_0": "S01E%02d",
        "version_priority_0": "100",
        "rule_key_0_0": "video",
        "rule_pattern_0_0": r"Show \[(\d{2})\].*\.mp4$",
        "rule_output_0_0": "strm",
        "rule_suffix_0_0": ".strm",
        "rule_offset_0_0": "0",
        "mapping_source": str(source.parent),
        "mapping_media": "/videos",
    }
    data.update(overrides)
    return data


def preview_token(response: httpx.Response) -> str:
    match = re.search(r'name="preview_token" value="([0-9a-f]+)"', response.text)
    assert match is not None, response.text
    return match[1]


@pytest.mark.anyio
async def test_health_openapi_and_stable_not_found_error(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, _, _, _ = api
    assert (await client.get("/health")).json() == {"status": "ok"}
    paths = (await client.get("/openapi.json")).json()["paths"]
    assert "/api/tasks" in paths
    assert "/api/tasks/{task_id}/scan" in paths
    response = await client.get("/api/tasks/999")
    assert response.status_code == 404
    assert response.json()["code"] == "task_not_found"

    html_404 = await client.get("/tasks/999", headers={"accept": "text/html"})
    assert html_404.status_code == 404
    assert "任务不存在" in html_404.text
    assert "返回任务总览" in html_404.text


@pytest.mark.anyio
async def test_server_rendered_dashboard_and_task_detail(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    empty = await client.get("/")
    assert empty.status_code == 200
    assert "还没有同步任务" in empty.text

    task = await create_task(client, source, destination)
    dashboard = await client.get("/")
    assert "show-s01" in dashboard.text
    assert "已暂停" in dashboard.text

    detail = await client.get(f"/tasks/{task['id']}")
    assert detail.status_code == 200
    assert str(source) in detail.text
    assert str(destination) in detail.text
    assert 'name="interval_seconds" type="number" min="1" value="300"' in detail.text

    form = await client.get("/tasks/new")
    assert "基础信息与目录" in form.text
    assert "资源版本与规则" in form.text
    assert '<section class="panel form-section" data-step-panel="4">' in form.text
    assert "4. 预览确认" in form.text
    assert "生成 dry-run 预览" in form.text
    assert '<li class="active">' not in form.text
    assert 'name="source_root" required readonly' in form.text
    assert 'data-directory-picker="source"' in form.text
    styles = await client.get("/static/app.css")
    assert ".steps li.current" in styles.text
    assert "border-bottom:3px solid var(--accent)" in styles.text
    assert "button:disabled" in styles.text
    assert ".form-actions:not([hidden]) { display:flex; }" in styles.text
    assert '.step-actions [data-step-next] { margin-left:auto; }' in styles.text
    assert ".page-heading { flex-direction:column; align-items:stretch; }" in styles.text
    scripts = await client.get("/static/app.js")
    assert "next.hidden = step >= 4;" in scripts.text
    assert "submitActions.hidden = step !== 4;" in scripts.text


@pytest.mark.anyio
async def test_html_schedule_controls_and_edit_navigation_reflect_current_state(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    task = await create_task(client, source, destination)
    task_id = task["id"]

    started = await client.post(
        f"/tasks/{task_id}/schedule/start",
        data={"interval_seconds": "3"},
        follow_redirects=False,
    )
    assert started.status_code == 303
    paused = await client.post(
        f"/tasks/{task_id}/schedule/pause",
        follow_redirects=False,
    )
    assert paused.status_code == 303
    scanned = await client.post(f"/tasks/{task_id}/scan", follow_redirects=False)
    assert scanned.status_code == 303

    detail = await client.get(f"/tasks/{task_id}")
    assert 'name="interval_seconds" type="number" min="1" value="3"' in detail.text
    assert "<dt>下次运行</dt><dd>暂停中</dd>" in detail.text
    assert " UTC" in detail.text
    assert '<details class="noop-runs" data-log-key="noop">' in detail.text
    assert "<summary>1 条无操作成功记录</summary>" in detail.text

    home = await client.get("/")
    assert '<aside class="sidebar"' not in home.text
    assert '<aside class="sidebar"' in detail.text
    assert f'href="/tasks/{task_id}" class="sidebar-task active"' in detail.text

    new_form = await client.get("/tasks/new")
    assert '<aside class="sidebar"' not in new_form.text
    assert "← 返回任务总览" in new_form.text
    edit_form = await client.get(f"/tasks/{task_id}/edit")
    assert '<aside class="sidebar"' not in edit_form.text
    assert "← 返回任务详情" in edit_form.text


@pytest.mark.anyio
async def test_html_form_previews_creates_and_updates_versioned_task(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    data = task_form_data(source, destination)
    (source / "Show [01].mp4").touch()

    prepared = await client.post("/tasks/prepare", data=data)
    assert prepared.status_code == 200, prepared.text
    assert "dry-run 预览" in prepared.text
    assert "确认创建任务" in prepared.text
    assert "<code>S01E01.strm</code>" in prepared.text
    assert "<code>Show [01].mp4</code>" in prepared.text
    assert not (destination / "S01E01.strm").exists()
    assert (await client.get("/api/tasks")).json() == []

    refused = await client.post("/tasks/create", data=data)
    assert refused.status_code == 409
    (source / "Show [02].mp4").touch()
    stale = await client.post(
        "/tasks/create", data={**data, "preview_token": preview_token(prepared)}
    )
    assert stale.status_code == 409
    assert "<code>S01E02.strm</code>" in stale.text
    assert (await client.get("/api/tasks")).json() == []

    created = await client.post(
        "/tasks/create", data={**data, "preview_token": preview_token(stale)}
    )
    assert created.status_code == 303, created.text
    task = (await client.get("/api/tasks")).json()[0]
    assert task["rules"][0]["version_key"] == "release-a"

    task_id = task["id"]
    edit = await client.get(f"/tasks/{task_id}/edit")
    assert edit.status_code == 200
    assert "编辑同步任务" in edit.text
    assert "release-a" in edit.text

    changed = {**data, "last_episode": "24"}
    prepared_update = await client.post(f"/tasks/{task_id}/prepare", data=changed)
    assert "确认创建任务" not in prepared_update.text
    assert "确认更新任务" in prepared_update.text
    updated = await client.post(
        f"/tasks/{task_id}/update",
        data={**changed, "preview_token": preview_token(prepared_update)},
        follow_redirects=False,
    )
    assert updated.status_code == 303, updated.text
    assert (await client.get(f"/api/tasks/{task_id}")).json()["last_episode"] == 24

    invalid = await client.post(
        f"/tasks/{task_id}/prepare",
        data={**changed, "rule_pattern_0_0": "("},
    )
    assert invalid.status_code == 400
    assert "配置未通过验证" in invalid.text
    assert "invalid source_pattern" in invalid.text


@pytest.mark.anyio
async def test_html_form_requires_separate_confirmation_for_destination_creation(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, _, destination_root = api
    missing = destination_root / "Form Show"
    data = task_form_data(
        source,
        missing,
        task_key="missing-form-show",
        create_destination_if_missing="on",
    )

    prepared = await client.post("/tasks/prepare", data=data)
    assert prepared.status_code == 200
    assert 'name="confirm_destination_creation"' in prepared.text
    assert not missing.exists()

    data["preview_token"] = preview_token(prepared)
    refused = await client.post("/tasks/create", data=data)
    assert refused.status_code == 409
    assert not missing.exists()
    accepted = await client.post(
        "/tasks/create",
        data={**data, "confirm_destination_creation": "on"},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    assert missing.is_dir()


@pytest.mark.anyio
async def test_prepare_create_update_and_delete_are_explicit(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    payload = task_payload(source, destination)

    prepared = await client.post("/api/tasks/prepare", json=payload)
    assert prepared.status_code == 200
    assert prepared.json()["valid"] is True
    assert (await client.get("/api/tasks")).json() == []

    refused = await client.post("/api/tasks", json=payload)
    assert refused.status_code == 409
    assert refused.json()["code"] == "confirmation_required"

    task = await create_task(client, source, destination)
    task_id = task["id"]
    changed = task_payload(source, destination, last_episode=12)
    preview = await client.post(f"/api/tasks/{task_id}/prepare-update", json=changed)
    assert preview.json()["valid"] is True
    updated = await client.put(
        f"/api/tasks/{task_id}", json={**changed, "confirmed": True}
    )
    assert updated.status_code == 200
    assert updated.json()["last_episode"] == 12

    deleted = await client.delete(f"/api/tasks/{task_id}")
    assert deleted.status_code == 204
    assert (await client.get("/api/tasks")).json() == []


@pytest.mark.anyio
async def test_scan_logs_and_schedule_work_together(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    (source / "Show [01].mp4").write_bytes(b"video")
    task_id = (await create_task(client, source, destination))["id"]

    preview = await client.post(f"/api/tasks/{task_id}/preview")
    assert preview.json()["plan"]["summary"]["create_count"] == 1
    assert tuple(destination.iterdir()) == ()

    scanned = await client.post(f"/api/tasks/{task_id}/scan")
    assert scanned.status_code == 200
    assert scanned.json()["status"] == "succeeded"
    target = destination / "S01E01.strm"
    assert target.is_file()
    no_op_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert no_op_scan.status_code == 200
    detail = await client.get(f"/tasks/{task_id}")
    marker = '<details class="noop-runs" data-log-key="noop">'
    visible_runs, folded_runs = detail.text.split(marker, 1)
    assert "创建 1 · 更新 0 · 删除 0" in visible_runs
    assert "创建 0 · 更新 0 · 删除 0" in folded_runs
    assert "<summary>1 条无操作成功记录</summary>" in folded_runs
    logs = (await client.get(f"/api/tasks/{task_id}/logs")).json()
    assert logs[0]["status"] == "succeeded"

    started = await client.post(
        f"/api/tasks/{task_id}/schedule/start", json={"interval_seconds": 3600}
    )
    assert started.json()["enabled"] is True
    paused = await client.post(f"/api/tasks/{task_id}/schedule/pause")
    assert paused.json()["enabled"] is False

    await client.delete(f"/api/tasks/{task_id}")
    assert target.is_file()


@pytest.mark.anyio
async def test_directory_picker_validation_and_confirmed_creation(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, _, destination_root = api
    missing = destination_root / "New Show"
    roots = await client.get("/api/directories", params={"scope": "source"})
    assert roots.json()[0]["path"] == str(source)
    outside = await client.get(
        "/api/directories", params={"scope": "source", "path": str(source.parent)}
    )
    assert outside.status_code == 400
    assert outside.json()["code"] == "invalid_request"
    validation = await client.post(
        "/api/directories/validate",
        json={"scope": "destination", "path": str(missing)},
    )
    assert validation.json()["status"] == "creatable"

    payload = task_payload(
        source, missing, create_destination_if_missing=True, confirmed=True
    )
    refused = await client.post("/api/tasks", json=payload)
    assert refused.status_code == 409
    assert not missing.exists()
    created = await client.post(
        "/api/tasks", json={**payload, "confirm_destination_creation": True}
    )
    assert created.status_code == 201
    assert missing.is_dir()


@pytest.mark.anyio
async def test_rule_diagnostic_does_not_create_a_task(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, _, _, _ = api
    response = await client.post(
        "/api/rules/test",
        json={
            "pattern": r"Show \[(\d{2})\].*\.mp4$",
            "filename": "Show [03].mp4",
            "episode_offset": 1,
        },
    )
    assert response.json() == {"matched": True, "episode": 4, "error": None}
    invalid = await client.post(
        "/api/rules/test", json={"pattern": "(", "filename": "Show [03].mp4"}
    )
    assert invalid.json()["matched"] is False
    assert invalid.json()["error"].startswith("invalid regular expression")
    assert (await client.get("/api/tasks")).json() == []


@pytest.mark.anyio
async def test_step_validation_notices_and_locked_roots_in_edit_flow(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, destination_root = api
    (source / "Show [01].mp4").touch()
    task = await create_task(client, source, destination)
    task_id = task["id"]

    duplicate_step = await client.post(
        "/tasks/validate-step/1",
        data=task_form_data(source, destination, task_key="show-s01"),
    )
    assert duplicate_step.status_code == 400
    assert "已存在" in duplicate_step.json()["errors"][0]

    bad_range = await client.post(
        "/tasks/validate-step/1",
        data=task_form_data(
            source, destination, task_key="range-check", first_episode="5", last_episode="2"
        ),
    )
    assert bad_range.status_code == 400
    assert "末集不能小于首集" in bad_range.json()["errors"][0]

    bad_number = await client.post(
        "/tasks/prepare",
        data=task_form_data(source, destination, task_key="bad-num", first_episode=""),
    )
    assert bad_number.status_code == 400
    assert "首集不能为空" in bad_number.text

    scanned = await client.post(f"/tasks/{task_id}/scan", follow_redirects=False)
    assert scanned.status_code == 303
    detail = await client.get(f"/tasks/{task_id}")
    assert "扫描已完成" in detail.text
    assert "规则与路径映射" in detail.text
    assert "1 个版本" in detail.text
    assert "1 条映射" in detail.text
    assert 'data-copy-label="源目录"' in detail.text
    assert "成功" in detail.text

    detail_reload = await client.get(f"/tasks/{task_id}")
    assert "扫描已完成" not in detail_reload.text

    edit_page = await client.get(f"/tasks/{task_id}/edit")
    assert "源目录与目标目录已锁定不可修改" in edit_page.text

    moved_dest = await client.post(
        "/tasks/validate-step/1",
        data=task_form_data(
            source,
            destination_root / "Other",
            task_key="show-s01",
            editing_task_id=str(task_id),
            create_destination_if_missing="on",
        ),
    )
    assert moved_dest.status_code == 400
    assert any("不能修改目标目录" in err for err in moved_dest.json()["errors"])

    quick_scan = await client.post(
        f"/tasks/{task_id}/scan",
        data={"next": "/"},
        follow_redirects=False,
    )
    assert quick_scan.status_code == 303
    assert quick_scan.headers["location"] == "/"

    strm_file = destination / "S01E01.strm"
    assert strm_file.read_text(encoding="utf-8") == "/videos/source/Show [01].mp4\n"

    remapped = task_payload(
        source,
        destination,
        path_mappings=[{"source_prefix": str(source.parent), "media_prefix": "/anime"}],
    )
    preview = await client.post(f"/api/tasks/{task_id}/prepare-update", json=remapped)
    assert preview.status_code == 200
    assert preview.json()["plan"]["summary"]["update_count"] == 1
    assert preview.json()["plan"]["actions"][0]["reason"] == "content_changed"

    updated = await client.put(
        f"/api/tasks/{task_id}", json={**remapped, "confirmed": True}
    )
    assert updated.status_code == 200

    rescan = await client.post(f"/api/tasks/{task_id}/scan")
    assert rescan.status_code == 200
    assert rescan.json()["plan"]["summary"]["update_count"] == 1
    assert strm_file.read_text(encoding="utf-8") == "/anime/source/Show [01].mp4\n"

    steady = await client.post(f"/api/tasks/{task_id}/scan")
    assert steady.status_code == 200
    assert steady.json()["plan"]["summary"]["update_count"] == 0


@pytest.mark.anyio
async def test_overwrite_existing_toggle_adopts_preexisting_files_and_warns_in_preview(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    (source / "Show [01].mp4").write_bytes(b"video1")
    (source / "Show [02].mp4").write_bytes(b"video2")
    (source / "Show [03].mp4").write_bytes(b"video3")
    (source / "Show [04].mp4").write_bytes(b"video4")
    # 01 & 02: different content; 03: identical content (adopt); 04: absent (create)
    (destination / "S01E01.strm").write_text("/old/Show [01].mp4\n", encoding="utf-8")
    (destination / "S01E02.strm").write_text("/old/Show [02].mp4\n", encoding="utf-8")
    (destination / "S01E03.strm").write_text(
        "/videos/source/Show [03].mp4\n", encoding="utf-8"
    )

    prep = await client.post("/api/tasks/prepare", json=task_payload(source, destination))
    assert prep.status_code == 200
    assert any("2 个内容不同的同名文件" in warning for warning in prep.json()["warnings"])

    created = await create_task(client, source, destination)
    task_id = created["id"]
    assert created["overwrite_existing"] is False

    preview = await client.post(f"/api/tasks/{task_id}/preview")
    assert preview.status_code == 200
    assert any("2 个内容不同的同名文件" in warning for warning in preview.json()["warnings"])

    preview_html = await client.get(f"/tasks/{task_id}/preview")
    assert "2 个内容不同的同名文件" in preview_html.text
    assert "创建 <strong>1</strong>" in preview_html.text
    assert "接管 <strong>1</strong>" in preview_html.text
    assert "将拒绝覆盖 <strong>2</strong>" in preview_html.text
    assert "目标已存在且内容一致，扫描时将跳过写入并纳入托管" in preview_html.text

    refused = await client.post(f"/api/tasks/{task_id}/scan")
    assert refused.status_code == 200
    assert refused.json()["status"] == "failed"
    logs = (await client.get(f"/api/tasks/{task_id}/logs")).json()
    assert "(×2)" in (logs[0]["error"] or "")
    assert (destination / "S01E01.strm").read_text(encoding="utf-8") == "/old/Show [01].mp4\n"

    # Enable overwrite_existing through HTML form update flow
    prepared_html = await client.post(
        f"/tasks/{task_id}/prepare",
        data=task_form_data(
            source,
            destination,
            task_key="show-s01",
            overwrite_existing="on",
        ),
    )
    assert prepared_html.status_code == 200
    assert "已启用覆盖更新" in prepared_html.text
    assert "覆盖更新 <strong>2</strong>" in prepared_html.text
    assert "接管 <strong>2</strong>" in prepared_html.text
    updated_html = await client.post(
        f"/tasks/{task_id}/update",
        data=task_form_data(
            source,
            destination,
            task_key="show-s01",
            overwrite_existing="on",
            preview_token=preview_token(prepared_html),
        ),
        follow_redirects=False,
    )
    assert updated_html.status_code == 303

    detail_html = await client.get(f"/tasks/{task_id}")
    assert "允许覆盖更新" in detail_html.text

    adopted = await client.post(f"/api/tasks/{task_id}/scan")
    assert adopted.status_code == 200
    assert adopted.json()["status"] == "succeeded"
    assert (destination / "S01E01.strm").read_text(encoding="utf-8") == (
        "/videos/source/Show [01].mp4\n"
    )
    assert (destination / "S01E02.strm").read_text(encoding="utf-8") == (
        "/videos/source/Show [02].mp4\n"
    )
    assert (destination / "S01E03.strm").read_text(encoding="utf-8") == (
        "/videos/source/Show [03].mp4\n"
    )
    assert (destination / "S01E04.strm").read_text(encoding="utf-8") == (
        "/videos/source/Show [04].mp4\n"
    )

    # Second scan is now steady because all four targets are adopted into managed state.
    steady = await client.post(f"/api/tasks/{task_id}/scan")
    assert steady.status_code == 200
    assert steady.json()["plan"]["summary"]["create_count"] == 0
    assert steady.json()["plan"]["summary"]["update_count"] == 0


@pytest.mark.anyio
async def test_companion_cleanup_option_previews_deletes_and_logs_companions(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    video = source / "Show [25].mp4"
    video.write_bytes(b"video25")
    template = "S01E%02d - 简繁日内封★桜都字幕组"

    # Reject unsafe traversal suffix in HTML form
    bad_form = await client.post(
        "/tasks/prepare",
        data=task_form_data(
            source,
            destination,
            version_template_0=template,
            cleanup_companions="on",
            companion_cleanup_suffixes="../escape.nfo",
        ),
    )
    assert bad_form.status_code == 400
    assert "伴随文件后缀无效" in bad_form.text

    # Create task via HTML form with companion cleanup enabled
    prepared = await client.post(
        "/tasks/prepare",
        data=task_form_data(
            source,
            destination,
            task_key="companion-show",
            version_template_0=template,
            cleanup_companions="on",
            companion_cleanup_suffixes=".nfo, -thumb.jpg",
        ),
    )
    assert prepared.status_code == 200
    created_resp = await client.post(
        "/tasks/create",
        data=task_form_data(
            source,
            destination,
            task_key="companion-show",
            version_template_0=template,
            cleanup_companions="on",
            companion_cleanup_suffixes=".nfo, -thumb.jpg",
            preview_token=preview_token(prepared),
        ),
        follow_redirects=False,
    )
    assert created_resp.status_code == 303
    task_id = int(created_resp.headers["location"].rsplit("/", 1)[1])

    detail = await client.get(f"/tasks/{task_id}")
    assert ".nfo, -thumb.jpg" in detail.text

    initial_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert initial_scan.status_code == 200
    assert initial_scan.json()["status"] == "succeeded"

    stem = "S01E25 - 简繁日内封★桜都字幕组"
    strm_file = destination / f"{stem}.strm"
    nfo_file = destination / f"{stem}.nfo"
    thumb_file = destination / f"{stem}-thumb.jpg"
    tvshow_nfo = destination / "tvshow.nfo"
    assert strm_file.is_file()
    nfo_file.write_text("<episodedetails/>", encoding="utf-8")
    thumb_file.write_bytes(b"thumb")
    tvshow_nfo.write_text("<tvshow/>", encoding="utf-8")

    # Remove source video so next sync deletes STRM + companion files
    video.unlink()

    preview_api = await client.post(f"/api/tasks/{task_id}/preview")
    assert preview_api.status_code == 200
    assert set(preview_api.json()["companion_deletions"]) == {nfo_file.name, thumb_file.name}

    preview_html = await client.get(f"/tasks/{task_id}/preview")
    assert "连带清理 <strong>2</strong>" in preview_html.text
    assert nfo_file.name in preview_html.text
    assert thumb_file.name in preview_html.text

    delete_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert delete_scan.status_code == 200
    assert delete_scan.json()["status"] == "succeeded"
    assert not strm_file.exists()
    assert not nfo_file.exists()
    assert not thumb_file.exists()
    assert tvshow_nfo.exists()

    logs = (await client.get(f"/api/tasks/{task_id}/logs")).json()
    logged_targets = {action["target_relative_path"] for action in logs[0]["actions"]}
    assert {strm_file.name, nfo_file.name, thumb_file.name} <= logged_targets

    detail_after_delete = await client.get(f"/tasks/{task_id}")
    assert "-2 连带清理" in detail_after_delete.text
    assert '<span class="action-tag action-tag-danger">连带清理</span>' in detail_after_delete.text
    assert "随同名 STRM 文件删除一并清理" in detail_after_delete.text
    assert ">executed<" not in detail_after_delete.text


@pytest.mark.anyio
async def test_action_logs_match_dry_run_semantics_for_adopt_overwrite_and_refused(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source, destination, _ = api
    (source / "Show [01].mp4").write_bytes(b"ep1")
    (source / "Show [02].mp4").write_bytes(b"ep2")
    (destination / "S01E01.strm").write_text("/videos/source/Show [01].mp4\n", encoding="utf-8")
    (destination / "S01E02.strm").write_text("/old/path/Show [02].mp4\n", encoding="utf-8")

    # First scan with overwrite_existing=False: S01E01 adopted, S01E02 refused
    task = await create_task(client, source, destination)
    task_id = task["id"]
    first_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert first_scan.status_code == 200
    assert first_scan.json()["status"] == "failed"

    detail_refused = await client.get(f"/tasks/{task_id}")
    assert "1 接管" in detail_refused.text
    assert "1 拒绝覆盖" in detail_refused.text
    assert '<span class="action-tag action-tag-info">接管</span>' in detail_refused.text
    assert '<span class="action-tag action-tag-danger">拒绝覆盖</span>' in detail_refused.text
    assert "目标已存在且内容一致，已跳过写入并纳入托管" in detail_refused.text
    assert "目标已存在且内容不同，已拒绝覆盖" in detail_refused.text

    # Enable overwrite_existing=True and scan again: S01E01 adopted, S01E02 overwritten
    updated = await client.put(
        f"/api/tasks/{task_id}",
        json={**task_payload(source, destination, overwrite_existing=True), "confirmed": True},
    )
    assert updated.status_code == 200
    second_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert second_scan.status_code == 200
    assert second_scan.json()["status"] == "succeeded"

    detail_overwritten = await client.get(f"/tasks/{task_id}")
    assert "~1 覆盖更新" in detail_overwritten.text
    assert '<span class="action-tag action-tag-warning">覆盖更新</span>' in detail_overwritten.text
    assert "目标已存在且内容不同，已原子替换并纳入托管" in detail_overwritten.text
    assert ">executed<" not in detail_overwritten.text


@pytest.mark.anyio
async def test_missing_source_records_failure_and_supports_manual_cleanup(
    api: tuple[httpx.AsyncClient, Path, Path, Path],
) -> None:
    client, source_root, destination, _ = api
    show_source = source_root / "RemovedShow"
    show_source.mkdir()
    video = show_source / "Show [01].mp4"
    video.write_bytes(b"video")

    payload = {
        **task_payload(show_source, destination, task_key="removed-show"),
        "companion_cleanup_suffixes": [".nfo", "-thumb.jpg"],
        "confirmed": True,
    }
    created = await client.post("/api/tasks", json=payload)
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    # Initial scan creates S01E01.strm; also add companion files and start schedule
    scan_ok = await client.post(f"/api/tasks/{task_id}/scan")
    assert scan_ok.status_code == 200
    strm_file = destination / "S01E01.strm"
    nfo_file = destination / "S01E01.nfo"
    thumb_file = destination / "S01E01-thumb.jpg"
    assert strm_file.is_file()
    nfo_file.write_text("<episodedetails/>", encoding="utf-8")
    thumb_file.write_bytes(b"thumb")
    started = await client.post(
        f"/api/tasks/{task_id}/schedule/start", json={"interval_seconds": 300}
    )
    assert started.status_code == 200

    # Manual cleanup must be refused while source directory still exists
    refused_cleanup = await client.post(f"/api/tasks/{task_id}/cleanup")
    assert refused_cleanup.status_code == 400
    assert strm_file.is_file()

    # Delete the entire source directory
    video.unlink()
    show_source.rmdir()

    # Scanning now fails safely, preserves targets, and records a failed run
    failed_scan = await client.post(f"/api/tasks/{task_id}/scan")
    assert failed_scan.status_code == 400
    assert strm_file.is_file()
    assert nfo_file.is_file()
    logs = (await client.get(f"/api/tasks/{task_id}/logs")).json()
    assert logs[0]["status"] == "failed"
    assert logs[0]["error"] == "source directory does not exist"

    # Web scan route redirects gracefully instead of returning raw 400 JSON
    web_scan = await client.post(f"/tasks/{task_id}/scan", follow_redirects=False)
    assert web_scan.status_code == 303

    # Detail and preview pages show source-missing guidance with cleanup link
    detail = await client.get(f"/tasks/{task_id}")
    assert "源目录当前不存在" in detail.text
    assert f'/tasks/{task_id}/cleanup' in detail.text
    assert "为防止掉挂载误删已保留所有目标文件" in detail.text

    preview_page = await client.get(f"/tasks/{task_id}/preview")
    assert preview_page.status_code == 200
    assert "无法执行常规 dry-run 预览" in preview_page.text

    # Cleanup preview lists managed target + companion deletions without deleting yet
    cleanup_preview = await client.get(f"/tasks/{task_id}/cleanup")
    assert cleanup_preview.status_code == 200
    assert "S01E01.strm" in cleanup_preview.text
    assert "连带清理 <strong>2</strong>" in cleanup_preview.text
    assert strm_file.is_file()

    # Confirming cleanup deletes target + companion files and auto-pauses schedule
    cleanup_post = await client.post(f"/tasks/{task_id}/cleanup", follow_redirects=False)
    assert cleanup_post.status_code == 303
    assert not strm_file.exists()
    assert not nfo_file.exists()
    assert not thumb_file.exists()

    sched = (await client.get(f"/api/tasks/{task_id}/schedule")).json()
    assert sched["enabled"] is False
    detail_after = await client.get(f"/tasks/{task_id}")
    assert "已清理托管目标文件，并已暂停定时调度。" in detail_after.text
    assert "-2 连带清理" in detail_after.text
