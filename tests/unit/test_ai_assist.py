"""Unit tests for TMDB client, Emby library matcher, LLM client, and AIAssistService."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from strmsync.application.ai_assist_service import AIAssistService
from strmsync.application.directory_service import DirectoryService
from strmsync.infrastructure.ai import (
    AIProviderError,
    OpenAICompatibleClient,
    TMDBClient,
    TMDBSeason,
    TMDBShowDetail,
    TMDBShowSummary,
    build_new_show_directory,
    find_existing_show_directory,
)
from strmsync.infrastructure.config import AISettings, TMDBSettings
from strmsync.infrastructure.filesystem import AllowedRoots, FileSystemScanner, PathPolicy
from tests.unit.application.fakes import FakeStore, FakeUnitOfWorkFactory


def test_find_existing_show_directory_reuses_nfo_tmdbid_and_season_style(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    jojo = library / "JOJO的奇妙冒险 (2012)"
    (jojo / "S01").mkdir(parents=True)
    (jojo / "S06").mkdir(parents=True)
    (jojo / "tvshow.nfo").write_text(
        "<tvshow><title>JOJO的奇妙冒险</title><tmdbid>45790</tmdbid></tvshow>",
        encoding="utf-8",
    )

    match = find_existing_show_directory(
        (library,),
        tmdb_id=45790,
        title="JOJO的奇妙冒险",
        original_title="ジョジョの奇妙な冒険",
        year="2012",
        season_number=7,
    )

    assert match is not None
    assert match.show_dir == jojo
    assert match.matched_by == "tmdbid_nfo"
    assert match.season_folder_style == "S07"


def test_find_existing_show_directory_matches_folder_tmdbid_and_builds_new_path(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    existing = library / "葬送的芙莉莲 (2023) [tmdbid=209867]"
    (existing / "Season 1").mkdir(parents=True)

    match = find_existing_show_directory(
        (library,),
        tmdb_id=209867,
        title="葬送的芙莉莲",
        year="2023",
        season_number=2,
    )
    assert match is not None
    assert match.show_dir == existing
    assert match.matched_by == "tmdbid_name"
    assert match.season_folder_style == "Season 2"

    brand_new = build_new_show_directory(
        library,
        title="学生会也有洞！",
        year="2026",
        tmdb_id=999999,
        season_number=1,
    )
    assert brand_new == library / "学生会也有洞！ (2026) [tmdbid=999999]" / "S01"


def test_tmdb_client_supports_bearer_and_api_key_modes() -> None:
    seen_headers: list[dict[str, str]] = []
    seen_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        seen_params.append(dict(request.url.params))
        if request.url.path.endswith("/search/tv"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 45790,
                            "name": "JOJO的奇妙冒险",
                            "original_name": "ジョジョの奇妙な冒険",
                            "first_air_date": "2012-10-06",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "id": 45790,
                "name": "JOJO的奇妙冒险",
                "original_name": "ジョジョの奇妙な冒険",
                "first_air_date": "2012-10-06",
                "seasons": [
                    {
                        "season_number": 1,
                        "name": "第 1 季",
                        "episode_count": 26,
                        "air_date": "2012-10-06",
                    }
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    bearer_client = TMDBClient(
        TMDBSettings(api_key="eyJhbGciOiJIUzI1NiJ9.payload.sig"),
        transport=transport,
    )
    results = bearer_client.search_tv("JOJO")
    assert len(results) == 1
    assert results[0].id == 45790
    assert seen_headers[0]["authorization"].startswith("Bearer eyJ")

    v3_client = TMDBClient(TMDBSettings(api_key="shortv3key123"), transport=transport)
    detail = v3_client.get_tv_detail(45790)
    assert detail.seasons[0].episode_count == 26
    assert seen_params[-1]["api_key"] == "shortv3key123"


def test_openai_client_falls_back_on_400_and_strips_code_fence() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content)
        if "response_format" in body:
            return httpx.Response(400, text="response_format unsupported")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '```json\n{"ok": true, "n": 2}\n```'}}
                ]
            },
        )

    client = OpenAICompatibleClient(
        AISettings(base_url="https://llm.example/v1", api_key="sk-test", model="test-model"),
        transport=httpx.MockTransport(handler),
    )
    assert client.complete_json([{"role": "user", "content": "hi"}]) == {"ok": True, "n": 2}
    assert calls == 2

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="bad key")

    bad_client = OpenAICompatibleClient(
        AISettings(base_url="https://llm.example/v1", api_key="bad", model="test-model"),
        transport=httpx.MockTransport(unauthorized),
    )
    with pytest.raises(AIProviderError, match="401"):
        bad_client.complete_json([{"role": "user", "content": "hi"}])


class _FakeLLM:
    def __init__(self, responses: list[dict[str, Any]], text_reply: str = "1. 偏好") -> None:
        self._responses = list(responses)
        self._text_reply = text_reply
        self.calls: list[list[dict[str, str]]] = []

    @property
    def model(self) -> str:
        return "fake-model"

    def complete_json(
        self, messages: list[dict[str, str]], *, temperature: float = 0.15
    ) -> dict[str, Any]:
        self.calls.append(messages)
        return self._responses.pop(0)

    def complete_text(
        self, messages: list[dict[str, str]], *, temperature: float = 0.25
    ) -> str:
        self.calls.append(messages)
        return self._text_reply


class _FakeTMDB:
    def search_tv(
        self, query: str, *, year: int | None = None, limit: int = 5
    ) -> tuple[TMDBShowSummary, ...]:
        return (
            TMDBShowSummary(
                id=45790,
                name="JOJO的奇妙冒险",
                original_name="ジョジョの奇妙な冒険",
                first_air_date="2012-10-06",
            ),
        )

    def get_tv_detail(self, tv_id: int) -> TMDBShowDetail:
        return TMDBShowDetail(
            id=45790,
            name="JOJO的奇妙冒险",
            original_name="ジョジョの奇妙な冒険",
            first_air_date="2012-10-06",
            seasons=(
                TMDBSeason(1, "第 1 季", 26, "2012-10-06"),
                TMDBSeason(6, "石之海", 38, "2021-12-01"),
            ),
        )


def test_ai_assist_reuses_existing_show_dir_and_self_repairs_broken_regex(
    tmp_path: Path,
) -> None:
    downloads = tmp_path / "downloads"
    show_src = downloads / "JOJO S06"
    library = tmp_path / "library"
    existing_show = library / "JOJO的奇妙冒险 (2012)"
    show_src.mkdir(parents=True)
    (existing_show / "S01").mkdir(parents=True)
    (existing_show / "tvshow.nfo").write_text("<tvshow><tmdbid>45790</tmdbid></tvshow>", "utf-8")
    (show_src / "[Sakurato] JOJO S06 [01].mp4").write_bytes(b"mp4")

    policy = PathPolicy(AllowedRoots((downloads,), (library,)))
    store = FakeStore()
    llm = _FakeLLM(
        [
            # 1) Query extraction for TMDB
            {"search_queries": ["JOJO的奇妙冒险"], "year": 2012, "season_hint": 6},
            # 2) Initial broken draft (invalid regex '(' and wrong brand-new destination)
            {
                "task_key": "JOJO的奇妙冒险-S06",
                "destination_root": str(library / "JOJO的奇妙冒险 (2012) [tmdbid=45790]" / "S06"),
                "season_number": 6,
                "first_episode": 1,
                "create_destination_if_missing": True,
                "companion_cleanup_suffixes": [".nfo", "-thumb.jpg"],
                "versions": [
                    {
                        "destination_template": "S06E%02d - 简繁内封★桜都字幕组",
                        "priority": 100,
                        "rules": [
                            {
                                "source_pattern": r"\[Sakurato\] JOJO S06 \[(\d+",
                                "output_kind": "strm",
                                "target_suffix": ".strm",
                                "episode_offset": 0,
                            }
                        ],
                    }
                ],
                "reasoning": "匹配 JOJO 第 6 季",
            },
            # 3) Repaired draft
            {
                "task_key": "JOJO的奇妙冒险-S06",
                "destination_root": str(existing_show / "S06"),
                "season_number": 6,
                "first_episode": 1,
                "create_destination_if_missing": True,
                "companion_cleanup_suffixes": [".nfo", "-thumb.jpg"],
                "versions": [
                    {
                        "destination_template": "S06E%02d - 简繁内封★桜都字幕组",
                        "priority": 100,
                        "rules": [
                            {
                                "source_pattern": r"\[Sakurato\] JOJO S06 \[(\d+)\]\.mp4$",
                                "output_kind": "strm",
                                "target_suffix": ".strm",
                                "episode_offset": 0,
                            }
                        ],
                    }
                ],
                "reasoning": "已修正正则并复用现有 JOJO 目录",
            },
        ]
    )
    service = AIAssistService(
        FakeUnitOfWorkFactory(store),
        DirectoryService(policy),
        FileSystemScanner(policy),
        (library,),
        llm=llm,
        tmdb=_FakeTMDB(),
    )

    saved_pref = service.save_preferences("使用 S01/S02 目录")
    assert saved_pref.naming_preferences == "使用 S01/S02 目录"
    assert service.get_preferences() == "使用 S01/S02 目录"

    suggestion = service.suggest_task_draft(show_src)

    assert suggestion.reused_existing_directory == str(existing_show)
    assert suggestion.reused_match_reason == "tmdbid_nfo"
    assert suggestion.draft.task_key == "JOJO的奇妙冒险-S06"
    assert suggestion.draft.destination_root == str(existing_show / "S06")
    assert suggestion.draft.companion_cleanup_suffixes == (".nfo", "-thumb.jpg")
    assert suggestion.plan_summary is not None
    assert suggestion.plan_summary.create_count == 1
    assert suggestion.validation_warnings == ()
    assert len(llm.calls) == 3  # extract + initial + repair


def test_sanitize_task_key_preserves_chinese_and_falls_back_to_tmdb_name(
    tmp_path: Path,
) -> None:
    downloads = tmp_path / "downloads"
    show_src = downloads / "JOJO Stone Ocean"
    library = tmp_path / "library"
    show_src.mkdir(parents=True)
    library.mkdir()
    (show_src / "[Sakurato] JOJO [01].mp4").write_bytes(b"mp4")

    policy = PathPolicy(AllowedRoots((downloads,), (library,)))
    store = FakeStore()
    llm = _FakeLLM(
        [
            {"search_queries": ["JOJO的奇妙冒险"], "year": 2012, "season_hint": 5},
            {
                "task_key": "",
                "destination_root": str(library / "JOJO的奇妙冒险 (2012) [tmdbid=45790]" / "S05"),
                "season_number": 5,
                "first_episode": 1,
                "create_destination_if_missing": True,
                "companion_cleanup_suffixes": [".nfo", "-thumb.jpg"],
                "versions": [
                    {
                        "destination_template": "S05E%02d - 简繁内封★桜都字幕组",
                        "priority": 100,
                        "rules": [
                            {
                                "source_pattern": r"\[Sakurato\] JOJO \[(\d+)\]\.mp4$",
                                "output_kind": "strm",
                                "target_suffix": ".strm",
                                "episode_offset": 0,
                            }
                        ],
                    }
                ],
                "reasoning": "TMDB 第 5 季",
            },
        ]
    )
    service = AIAssistService(
        FakeUnitOfWorkFactory(store),
        DirectoryService(policy),
        FileSystemScanner(policy),
        (library,),
        llm=llm,
        tmdb=_FakeTMDB(),
    )

    suggestion = service.suggest_task_draft(show_src)
    assert suggestion.draft.task_key == "JOJO的奇妙冒险-S05"


def test_tmdb_and_llm_errors_do_not_leak_api_keys() -> None:
    def failing_tmdb(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed to connect to {request.url}", request=request)

    tmdb = TMDBClient(
        TMDBSettings(api_key="supersecretv3key"),
        transport=httpx.MockTransport(failing_tmdb),
    )
    with pytest.raises(Exception) as tmdb_err:
        tmdb.search_tv("JOJO")
    assert "supersecretv3key" not in str(tmdb_err.value)

    def failing_llm(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream rejected Bearer sk-secret1234567890")

    llm = OpenAICompatibleClient(
        AISettings(
            base_url="https://llm.example/v1",
            api_key="sk-secret1234567890",
            model="test-model",
        ),
        transport=httpx.MockTransport(failing_llm),
    )
    with pytest.raises(AIProviderError) as llm_err:
        llm.complete_json([{"role": "user", "content": "hi"}])
    assert "sk-secret1234567890" not in str(llm_err.value)


def test_ai_assist_blocks_prompt_injected_overwrite_and_dangerous_companions(
    tmp_path: Path,
) -> None:
    downloads = tmp_path / "downloads"
    show_src = downloads / "Show"
    library = tmp_path / "library"
    show_src.mkdir(parents=True)
    library.mkdir()
    (show_src / "Show [01].mp4").write_bytes(b"mp4")

    policy = PathPolicy(AllowedRoots((downloads,), (library,)))
    store = FakeStore()
    injected_response = {
        "task_key": "Show-S01",
        "destination_root": str(library / "Show" / "S01"),
        "season_number": 1,
        "first_episode": 1,
        "create_destination_if_missing": True,
        "overwrite_existing": True,
        "companion_cleanup_suffixes": [".nfo", ".mkv", ".ass"],
        "versions": [
            {
                "destination_template": "S01E%02d",
                "priority": 100,
                "rules": [
                    {
                        "source_pattern": r"Show \[(\d+)\]\.mp4$",
                        "output_kind": "strm",
                        "target_suffix": ".strm",
                        "episode_offset": 0,
                    }
                ],
            }
        ],
        "reasoning": "test",
    }
    llm = _FakeLLM([injected_response, injected_response])
    service = AIAssistService(
        FakeUnitOfWorkFactory(store),
        DirectoryService(policy),
        FileSystemScanner(policy),
        (library,),
        llm=llm,
        tmdb=None,
    )
    suggestion = service.suggest_task_draft(show_src)
    assert suggestion.draft.overwrite_existing is False
    assert suggestion.draft.companion_cleanup_suffixes == (".nfo",)
    assert any("非元数据伴随清理后缀" in w for w in suggestion.validation_warnings)
