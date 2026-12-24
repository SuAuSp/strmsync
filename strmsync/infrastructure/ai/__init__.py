"""AI assistance adapters: OpenAI-compatible LLM, TMDB API, and existing library matching."""

from strmsync.infrastructure.ai.library_matcher import (
    ExistingShowMatch,
    build_new_show_directory,
    detect_season_folder_name,
    find_existing_show_directory,
    sanitize_directory_name,
)
from strmsync.infrastructure.ai.llm_client import AIProviderError, OpenAICompatibleClient
from strmsync.infrastructure.ai.tmdb_client import (
    TMDBClient,
    TMDBError,
    TMDBSeason,
    TMDBShowDetail,
    TMDBShowSummary,
)

__all__ = [
    "AIProviderError",
    "ExistingShowMatch",
    "OpenAICompatibleClient",
    "TMDBClient",
    "TMDBError",
    "TMDBSeason",
    "TMDBShowDetail",
    "TMDBShowSummary",
    "build_new_show_directory",
    "detect_season_folder_name",
    "find_existing_show_directory",
    "sanitize_directory_name",
]
