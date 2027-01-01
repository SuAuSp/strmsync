"""Lightweight TMDB v3 API client for authoritative TV show and season metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from strmsync.infrastructure.config import TMDBSettings


class TMDBError(RuntimeError):
    """Raised when a TMDB API lookup fails."""


@dataclass(frozen=True, slots=True)
class TMDBSeason:
    season_number: int
    name: str
    episode_count: int
    air_date: str


@dataclass(frozen=True, slots=True)
class TMDBShowSummary:
    id: int
    name: str
    original_name: str
    first_air_date: str
    overview: str = ""

    @property
    def year(self) -> str:
        return self.first_air_date[:4] if len(self.first_air_date) >= 4 else ""


@dataclass(frozen=True, slots=True)
class TMDBShowDetail:
    id: int
    name: str
    original_name: str
    first_air_date: str
    seasons: tuple[TMDBSeason, ...]

    @property
    def year(self) -> str:
        return self.first_air_date[:4] if len(self.first_air_date) >= 4 else ""


class TMDBClient:
    """Query TMDB TV search and detail endpoints using either v3 API key or v4 Bearer token."""

    def __init__(
        self,
        settings: TMDBSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def _is_bearer_token(self) -> bool:
        key = self._settings.api_key
        return "." in key or len(key) > 40

    def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        query = dict(params)
        if self._is_bearer_token():
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        else:
            query["api_key"] = self._settings.api_key
        url = f"{self._settings.api_base}/{path.lstrip('/')}"
        try:
            with httpx.Client(
                timeout=self._settings.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.get(url, params=query, headers=headers)
        except httpx.TimeoutException as error:
            raise TMDBError("TMDB 请求超时，请稍后重试。") from error
        except httpx.HTTPError as error:
            raise TMDBError(f"TMDB 网络请求失败（{type(error).__name__}）。") from error
        if response.status_code == 401:
            raise TMDBError("TMDB API Key / Read Access Token 无效（401）。")
        if response.status_code >= 400:
            raise TMDBError(f"TMDB 返回错误状态码 {response.status_code}。")
        try:
            payload = response.json()
        except ValueError as error:
            raise TMDBError("TMDB 返回内容不是有效的 JSON。") from error
        if not isinstance(payload, dict):
            raise TMDBError("TMDB 返回数据结构异常。")
        return payload

    def search_tv(
        self,
        query: str,
        *,
        year: int | None = None,
        limit: int = 5,
    ) -> tuple[TMDBShowSummary, ...]:
        cleaned = query.strip()
        if not cleaned:
            return ()
        params: dict[str, str] = {
            "query": cleaned,
            "language": "zh-CN",
            "include_adult": "false",
        }
        if year is not None:
            params["first_air_date_year"] = str(year)
        payload = self._get_json("/search/tv", params)
        raw_results = payload.get("results") or []
        if not raw_results and year is not None:
            params.pop("first_air_date_year", None)
            payload = self._get_json("/search/tv", params)
            raw_results = payload.get("results") or []
        summaries: list[TMDBShowSummary] = []
        for item in raw_results[:limit]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), int):
                continue
            summaries.append(
                TMDBShowSummary(
                    id=item["id"],
                    name=str(item.get("name") or item.get("original_name") or "").strip(),
                    original_name=str(item.get("original_name") or "").strip(),
                    first_air_date=str(item.get("first_air_date") or "").strip(),
                    overview=str(item.get("overview") or "").strip()[:240],
                )
            )
        return tuple(summaries)

    def get_tv_detail(self, tv_id: int) -> TMDBShowDetail:
        payload = self._get_json(f"/tv/{tv_id}", {"language": "zh-CN"})
        raw_seasons = payload.get("seasons") or []
        seasons: list[TMDBSeason] = []
        for item in raw_seasons:
            if not isinstance(item, dict) or not isinstance(item.get("season_number"), int):
                continue
            seasons.append(
                TMDBSeason(
                    season_number=item["season_number"],
                    name=str(item.get("name") or "").strip(),
                    episode_count=int(item.get("episode_count") or 0),
                    air_date=str(item.get("air_date") or "").strip(),
                )
            )
        return TMDBShowDetail(
            id=int(payload["id"]),
            name=str(payload.get("name") or payload.get("original_name") or "").strip(),
            original_name=str(payload.get("original_name") or "").strip(),
            first_air_date=str(payload.get("first_air_date") or "").strip(),
            seasons=tuple(seasons),
        )
