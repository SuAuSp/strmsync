"""Integration tests for AI smart-fill HTTP API and form rendering."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from strmsync.application.ai_assist_service import AIAssistService
from strmsync.bootstrap import ApplicationRuntime, create_runtime
from strmsync.infrastructure.config import AppSettings
from strmsync.infrastructure.filesystem import AllowedRoots
from strmsync.web import create_app


class _StubLLM:
    @property
    def model(self) -> str:
        return "stub-gpt"

    def complete_json(
        self, messages: list[dict[str, str]], *, temperature: float = 0.15
    ) -> dict[str, Any]:
        return {
            "task_key": "seitokai-s01",
            "destination_root": "",
            "season_number": 1,
            "first_episode": 1,
            "last_episode": None,
            "create_destination_if_missing": True,
            "overwrite_existing": False,
            "companion_cleanup_suffixes": [".nfo", "-thumb.jpg"],
            "path_mappings": [{"source_prefix": "/downloads", "media_prefix": "/videos"}],
            "versions": [
                {
                    "destination_template": "S01E%02d - 简繁日内封★喵萌奶茶屋",
                    "priority": 100,
                    "rules": [
                        {
                            "source_pattern": r"\[Nekomoe\].*\[(\d+)\].*\.mp4$",
                            "output_kind": "strm",
                            "target_suffix": ".strm",
                            "episode_offset": 0,
                        }
                    ],
                }
            ],
            "reasoning": "按喵萌奶茶屋模板匹配第 1 季。",
        }

    def complete_text(
        self, messages: list[dict[str, str]], *, temperature: float = 0.25
    ) -> str:
        return "1. 模板统一用 S01E%02d - 字幕组"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def ai_client(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, Path, Path]]:
    source = tmp_path / "downloads" / "Seitokai"
    library = tmp_path / "library"
    source.mkdir(parents=True)
    library.mkdir()
    (source / "[Nekomoe][Seitokai][01].mp4").write_bytes(b"mp4")

    settings = AppSettings(
        database_path=tmp_path / "ai.sqlite3",
        allowed_roots=AllowedRoots((source.parent,), (library,)),
    )

    def runtime_factory(cfg: AppSettings) -> ApplicationRuntime:
        rt = create_runtime(cfg)
        rt.ai_assist = AIAssistService(
            rt.tasks._unit_of_work_factory,  # noqa: SLF001
            rt.directories,
            rt.sync._scanner,  # noqa: SLF001
            cfg.allowed_roots.destination_roots,
            llm=_StubLLM(),
            tmdb=None,
        )
        return rt

    app = create_app(settings, runtime_factory=runtime_factory)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, source, library


@pytest.mark.anyio
async def test_ai_endpoints_preferences_and_form_rendering(
    ai_client: tuple[httpx.AsyncClient, Path, Path],
) -> None:
    client, source, library = ai_client

    status_resp = await client.get("/api/ai/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["ai_enabled"] is True
    assert status_resp.json()["model"] == "stub-gpt"

    form_html = await client.get("/tasks/new")
    assert form_html.status_code == 200
    assert 'id="ai-dialog-open"' in form_html.text
    assert 'id="ai-assist-dialog"' in form_html.text
    assert 'id="ai-assist-box"' in form_html.text
    assert 'id="ai-preferences-dialog"' in form_html.text

    put_pref = await client.put(
        "/api/ai/preferences", json={"naming_preferences": "1. 使用 S01 子目录"}
    )
    assert put_pref.status_code == 200
    assert put_pref.json()["naming_preferences"] == "1. 使用 S01 子目录"

    sum_resp = await client.post("/api/ai/summarize-preferences")
    assert sum_resp.status_code == 200
    assert "S01" in sum_resp.json()["naming_preferences"]

    suggest = await client.post(
        "/api/ai/suggest-task",
        json={
            "source_root": str(source),
            "destination_root": str(library / "Seitokai" / "S01"),
            "user_hint": "第 1 季",
        },
    )
    assert suggest.status_code == 200
    data = suggest.json()
    assert data["draft"]["task_key"] == "seitokai-s01"
    assert data["draft"]["destination_root"] == str(library / "Seitokai" / "S01")
    assert data["draft"]["companion_cleanup_suffixes"] == [".nfo", "-thumb.jpg"]
    assert data["plan_summary"]["create_count"] == 1
    assert data["validation_warnings"] == []
