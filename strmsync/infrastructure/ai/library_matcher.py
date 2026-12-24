"""Discover existing Emby show directories (via tvshow.nfo or name) and format new ones."""

import re
from dataclasses import dataclass
from pathlib import Path

_TMDB_DIR_PATTERN = re.compile(
    r"(?:\[tmdbid\s*=\s*(\d+)\]|\{tmdb-(\d+)\}|\(tmdbid\s*=\s*(\d+)\))",
    re.IGNORECASE,
)
_TMDB_NFO_PATTERNS = (
    re.compile(r"<tmdbid>\s*(\d+)\s*</tmdbid>", re.IGNORECASE),
    re.compile(
        r"""<uniqueid\b[^>]*\btype\s*=\s*["']tmdb["'][^>]*>\s*(\d+)\s*</uniqueid>""",
        re.IGNORECASE,
    ),
)
_YEAR_SUFFIX_PATTERN = re.compile(r"\s*[\(\[（](\d{4})[\)\]）]\s*$")
_TAG_PATTERN = re.compile(r"\s*[\[\{][^\]\}]+[\]\}]\s*")
_NON_WORD_PATTERN = re.compile(r"[\s\-_.:：!！?？·•'\"“”‘’/\\()（）【】]+")
_UNSAFE_DIR_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True, slots=True)
class ExistingShowMatch:
    """An existing show folder in allowed_destination_roots matching a TMDB show."""

    show_dir: Path
    matched_by: str  # "tmdbid_nfo" | "tmdbid_name" | "title"
    season_folder_style: str  # e.g. "S02" or "Season 2"


def sanitize_directory_name(name: str) -> str:
    cleaned = _UNSAFE_DIR_CHARS.sub(" ", name).strip().rstrip(".")
    return re.sub(r"\s+", " ", cleaned) or "Show"


def _normalize_title(text: str) -> str:
    stripped = _TAG_PATTERN.sub(" ", text).strip()
    stripped = _YEAR_SUFFIX_PATTERN.sub("", stripped).strip()
    return _NON_WORD_PATTERN.sub("", stripped).lower()


def _extract_dir_tmdb_id(dirname: str) -> int | None:
    match = _TMDB_DIR_PATTERN.search(dirname)
    if match is None:
        return None
    for group in match.groups():
        if group:
            return int(group)
    return None


def _extract_nfo_tmdb_id(show_dir: Path) -> int | None:
    nfo_path = show_dir / "tvshow.nfo"
    if nfo_path.is_symlink() or not nfo_path.is_file():
        return None
    try:
        content = nfo_path.read_bytes()[:65536].decode("utf-8", errors="ignore")
    except OSError:
        return None
    for pattern in _TMDB_NFO_PATTERNS:
        match = pattern.search(content)
        if match:
            return int(match.group(1))
    return None


def detect_season_folder_name(show_dir: Path, season_number: int) -> str:
    """Match the existing season subfolder naming convention (e.g. S01 vs Season 1)."""
    try:
        child_names = [
            entry.name
            for entry in show_dir.iterdir()
            if not entry.is_symlink() and entry.is_dir()
        ]
    except OSError:
        return f"S{season_number:02d}"

    for name in child_names:
        if re.fullmatch(r"S\d{2,}", name):
            return f"S{season_number:02d}"
    for name in child_names:
        if re.fullmatch(r"Season\s+\d{2}", name, re.IGNORECASE):
            return f"Season {season_number:02d}"
        if re.fullmatch(r"Season\s+\d+", name, re.IGNORECASE):
            return f"Season {season_number}"
    return f"S{season_number:02d}"


def find_existing_show_directory(
    destination_roots: tuple[Path, ...],
    *,
    tmdb_id: int | None,
    title: str,
    original_title: str = "",
    year: str = "",
    season_number: int = 1,
) -> ExistingShowMatch | None:
    """Search 1st-level show folders inside destination_roots for an existing series directory."""
    candidate_titles = {
        _normalize_title(item) for item in (title, original_title) if _normalize_title(item)
    }
    title_match: Path | None = None
    title_year_match: Path | None = None

    for root in destination_roots:
        if root.is_symlink() or not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink() or not entry.is_dir():
                continue
            if tmdb_id is not None:
                dir_tmdb = _extract_dir_tmdb_id(entry.name)
                if dir_tmdb == tmdb_id:
                    return ExistingShowMatch(
                        show_dir=entry,
                        matched_by="tmdbid_name",
                        season_folder_style=detect_season_folder_name(entry, season_number),
                    )
                nfo_tmdb = _extract_nfo_tmdb_id(entry)
                if nfo_tmdb == tmdb_id:
                    return ExistingShowMatch(
                        show_dir=entry,
                        matched_by="tmdbid_nfo",
                        season_folder_style=detect_season_folder_name(entry, season_number),
                    )
            normalized = _normalize_title(entry.name)
            if normalized and normalized in candidate_titles:
                if year and year in entry.name and title_year_match is None:
                    title_year_match = entry
                elif title_match is None:
                    title_match = entry

    best_title = title_year_match or title_match
    if best_title is not None:
        return ExistingShowMatch(
            show_dir=best_title,
            matched_by="title",
            season_folder_style=detect_season_folder_name(best_title, season_number),
        )
    return None


def build_new_show_directory(
    destination_root: Path,
    *,
    title: str,
    year: str,
    tmdb_id: int | None,
    season_number: int = 1,
) -> Path:
    """Build standard Emby folder `<title> (<year>) [tmdbid=<id>]/S<season:02d>` for new shows."""
    safe_title = sanitize_directory_name(title)
    parts = [safe_title]
    if year and re.fullmatch(r"\d{4}", year):
        parts.append(f"({year})")
    if tmdb_id is not None:
        parts.append(f"[tmdbid={tmdb_id}]")
    show_folder = " ".join(parts)
    return destination_root / show_folder / f"S{season_number:02d}"
