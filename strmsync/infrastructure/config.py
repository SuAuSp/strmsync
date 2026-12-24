"""YAML configuration adapter for single-run stage-2 commands."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from strmsync.application.target_checks import normalize_companion_suffixes
from strmsync.domain import NamingRule, OutputKind, PathMapping, TaskConfig
from strmsync.domain.exceptions import ConfigurationError
from strmsync.domain.validation import validate_task
from strmsync.infrastructure.filesystem import AllowedRoots
from strmsync.infrastructure.security import is_valid_password_hash


class ConfigurationFileError(ValueError):
    """Raised when a YAML task file cannot be converted to typed models."""


@dataclass(frozen=True, slots=True)
class LoadedTask:
    task: TaskConfig
    allowed_roots: AllowedRoots
    create_destination_if_missing: bool = False
    overwrite_existing: bool = False
    companion_cleanup_suffixes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AuthSettings:
    username: str = "admin"
    password_hash: str | None = None
    session_secret: str | None = None
    session_ttl_seconds: int = 604800
    cookie_secure: bool = False


@dataclass(frozen=True, slots=True)
class AISettings:
    base_url: str
    api_key: str
    model: str
    timeout_seconds: float = 60.0


@dataclass(frozen=True, slots=True)
class TMDBSettings:
    api_key: str
    api_base: str = "https://api.themoviedb.org/3"
    timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class AppSettings:
    database_path: Path
    allowed_roots: AllowedRoots
    auth: AuthSettings | None = None
    ai: AISettings | None = None
    tmdb: TMDBSettings | None = None


def _as_mapping(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConfigurationFileError(f"{label} must be a mapping")
    return cast(Mapping[str, object], value)


def _required_string(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigurationFileError(f"{key} must be a non-empty string")
    return value


def _optional_int(data: Mapping[str, object], key: str, default: int | None) -> int | None:
    value = data.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationFileError(f"{key} must be an integer or null")
    return value


def _string_paths(data: Mapping[str, object], key: str) -> tuple[Path, ...]:
    value = data.get(key)
    if not isinstance(value, list) or not value:
        raise ConfigurationFileError(f"{key} must be a non-empty list")
    paths: list[Path] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ConfigurationFileError(f"{key} entries must be non-empty strings")
        paths.append(Path(item))
    return tuple(paths)


def _load_rules(data: Mapping[str, object]) -> tuple[NamingRule, ...]:
    value = data.get("rules")
    if not isinstance(value, list) or not value:
        raise ConfigurationFileError("rules must be a non-empty list")
    rules: list[NamingRule] = []
    for index, raw_rule in enumerate(value):
        item = _as_mapping(raw_rule, label=f"rules[{index}]")
        output_value = _required_string(item, "output_kind")
        try:
            output_kind = OutputKind(output_value)
        except ValueError as error:
            raise ConfigurationFileError(
                f"rules[{index}].output_kind must be 'strm' or 'copy'"
            ) from error
        episode_offset = _optional_int(item, "episode_offset", 0)
        priority = _optional_int(item, "priority", 0)
        if episode_offset is None or priority is None:
            raise ConfigurationFileError("episode_offset and priority cannot be null")
        rules.append(
            NamingRule(
                rule_key=_required_string(item, "rule_key"),
                source_pattern=_required_string(item, "source_pattern"),
                output_kind=output_kind,
                target_suffix=_required_string(item, "target_suffix"),
                destination_template=_required_string(item, "destination_template"),
                episode_offset=episode_offset,
                priority=priority,
            )
        )
    return tuple(rules)


def _load_mappings(data: Mapping[str, object]) -> tuple[PathMapping, ...]:
    value = data.get("path_mappings", [])
    if not isinstance(value, list):
        raise ConfigurationFileError("path_mappings must be a list")
    mappings: list[PathMapping] = []
    for index, raw_mapping in enumerate(value):
        item = _as_mapping(raw_mapping, label=f"path_mappings[{index}]")
        mappings.append(
            PathMapping(
                source_prefix=_required_string(item, "source_prefix"),
                media_prefix=_required_string(item, "media_prefix"),
            )
        )
    return tuple(mappings)


def load_task_file(path: Path) -> LoadedTask:
    """Load one YAML task without touching its configured media directories."""
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise ConfigurationFileError(f"cannot read task file {path}: {error}") from error
    data = _as_mapping(raw, label="task file")

    first_episode = _optional_int(data, "first_episode", 1)
    if first_episode is None:
        raise ConfigurationFileError("first_episode cannot be null")
    task = TaskConfig(
        task_key=_required_string(data, "task_key"),
        source_root=_required_string(data, "source_root"),
        destination_root=_required_string(data, "destination_root"),
        rules=_load_rules(data),
        path_mappings=_load_mappings(data),
        first_episode=first_episode,
        last_episode=_optional_int(data, "last_episode", None),
    )
    validate_task(task)

    create_destination = data.get("create_destination_if_missing", False)
    if not isinstance(create_destination, bool):
        raise ConfigurationFileError("create_destination_if_missing must be a boolean")
    overwrite_existing = data.get("overwrite_existing", False)
    if not isinstance(overwrite_existing, bool):
        raise ConfigurationFileError("overwrite_existing must be a boolean")
    raw_companions = data.get("companion_cleanup_suffixes", [])
    if not isinstance(raw_companions, list) or not all(
        isinstance(item, str) for item in raw_companions
    ):
        raise ConfigurationFileError("companion_cleanup_suffixes must be a list of strings")
    try:
        companion_suffixes = normalize_companion_suffixes(raw_companions)
    except ConfigurationError as error:
        raise ConfigurationFileError("; ".join(error.errors)) from error
    return LoadedTask(
        task=task,
        allowed_roots=AllowedRoots(
            source_roots=_string_paths(data, "allowed_source_roots"),
            destination_roots=_string_paths(data, "allowed_destination_roots"),
        ),
        create_destination_if_missing=create_destination,
        overwrite_existing=overwrite_existing,
        companion_cleanup_suffixes=companion_suffixes,
    )


def _parse_bool_env(raw: str, name: str) -> bool:
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationFileError(f"{name} must be a boolean")


def _load_auth(data: Mapping[str, object]) -> AuthSettings | None:
    raw_auth = data.get("auth")
    env_enabled = os.environ.get("STRMSYNC_AUTH_ENABLED")
    env_username = os.environ.get("STRMSYNC_AUTH_USERNAME")
    env_password_hash = os.environ.get("STRMSYNC_AUTH_PASSWORD_HASH")
    env_session_secret = os.environ.get("STRMSYNC_AUTH_SESSION_SECRET")
    env_session_ttl = os.environ.get("STRMSYNC_AUTH_SESSION_TTL")
    env_cookie_secure = os.environ.get("STRMSYNC_AUTH_COOKIE_SECURE")

    has_env = any(
        value is not None
        for value in (
            env_enabled,
            env_username,
            env_password_hash,
            env_session_secret,
            env_session_ttl,
            env_cookie_secure,
        )
    )
    if raw_auth is None and not has_env:
        return None

    section: Mapping[str, object] = (
        _as_mapping(raw_auth, label="auth") if raw_auth is not None else {}
    )
    if env_enabled is not None:
        enabled = _parse_bool_env(env_enabled, "STRMSYNC_AUTH_ENABLED")
    else:
        raw_enabled = section.get("enabled", True)
        if not isinstance(raw_enabled, bool):
            raise ConfigurationFileError("auth.enabled must be a boolean")
        enabled = raw_enabled
    if not enabled:
        return None

    raw_username = env_username if env_username is not None else section.get("username", "admin")
    raw_hash = (
        env_password_hash if env_password_hash is not None else section.get("password_hash")
    )
    if not isinstance(raw_username, str) or not raw_username.strip():
        raise ConfigurationFileError("auth.username must be a non-empty string")
    if raw_hash is not None and (
        not isinstance(raw_hash, str) or not is_valid_password_hash(raw_hash)
    ):
        raise ConfigurationFileError(
            "auth.password_hash must be a valid hash generated by 'strmsync auth hash-password'"
        )

    raw_secret = (
        env_session_secret if env_session_secret is not None else section.get("session_secret")
    )
    if raw_secret is not None and (not isinstance(raw_secret, str) or not raw_secret.strip()):
        raise ConfigurationFileError("auth.session_secret must be a non-empty string or null")

    if env_session_ttl is not None:
        try:
            session_ttl = int(env_session_ttl)
        except ValueError as error:
            raise ConfigurationFileError("STRMSYNC_AUTH_SESSION_TTL must be an integer") from error
    else:
        parsed_ttl = _optional_int(section, "session_ttl_seconds", 604800)
        if parsed_ttl is None:
            raise ConfigurationFileError("auth.session_ttl_seconds cannot be null")
        session_ttl = parsed_ttl
    if session_ttl < 60:
        raise ConfigurationFileError("auth.session_ttl_seconds must be at least 60")

    if env_cookie_secure is not None:
        cookie_secure = _parse_bool_env(env_cookie_secure, "STRMSYNC_AUTH_COOKIE_SECURE")
    else:
        raw_secure = section.get("cookie_secure", False)
        if not isinstance(raw_secure, bool):
            raise ConfigurationFileError("auth.cookie_secure must be a boolean")
        cookie_secure = raw_secure

    return AuthSettings(
        username=raw_username.strip(),
        password_hash=raw_hash,
        session_secret=raw_secret.strip() if isinstance(raw_secret, str) else None,
        session_ttl_seconds=session_ttl,
        cookie_secure=cookie_secure,
    )


def _load_ai(data: Mapping[str, object]) -> AISettings | None:
    raw_ai = data.get("ai")
    env_base = os.environ.get("STRMSYNC_AI_BASE_URL")
    env_key = os.environ.get("STRMSYNC_AI_API_KEY")
    env_model = os.environ.get("STRMSYNC_AI_MODEL")
    env_timeout = os.environ.get("STRMSYNC_AI_TIMEOUT")
    has_env = any(v is not None and v.strip() for v in (env_base, env_key, env_model))
    if raw_ai is None and not has_env:
        return None
    section: Mapping[str, object] = (
        _as_mapping(raw_ai, label="ai") if raw_ai is not None else {}
    )
    api_key = (
        env_key.strip()
        if env_key is not None and env_key.strip()
        else str(section.get("api_key") or "").strip()
    )
    if not api_key:
        return None
    base_url = (
        env_base.strip()
        if env_base is not None and env_base.strip()
        else str(section.get("base_url") or "https://api.openai.com/v1").strip()
    )
    model = (
        env_model.strip()
        if env_model is not None and env_model.strip()
        else str(section.get("model") or "").strip()
    )
    if not model:
        raise ConfigurationFileError(
            "STRMSYNC_AI_MODEL (or ai.model) must be set when AI is enabled"
        )
    raw_timeout = (
        env_timeout.strip()
        if env_timeout is not None and env_timeout.strip()
        else section.get("timeout_seconds", 60.0)
    )
    try:
        timeout = float(raw_timeout)  # type: ignore[arg-type]
    except (TypeError, ValueError) as error:
        raise ConfigurationFileError("STRMSYNC_AI_TIMEOUT must be a number") from error
    if timeout <= 0:
        raise ConfigurationFileError("STRMSYNC_AI_TIMEOUT must be positive")
    return AISettings(
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        model=model,
        timeout_seconds=timeout,
    )


def _load_tmdb(data: Mapping[str, object]) -> TMDBSettings | None:
    raw_tmdb = data.get("tmdb")
    env_key = os.environ.get("STRMSYNC_TMDB_API_KEY")
    env_base = os.environ.get("STRMSYNC_TMDB_API_BASE")
    has_env = bool(env_key and env_key.strip())
    if raw_tmdb is None and not has_env:
        return None
    section: Mapping[str, object] = (
        _as_mapping(raw_tmdb, label="tmdb") if raw_tmdb is not None else {}
    )
    api_key = (
        env_key.strip()
        if env_key is not None and env_key.strip()
        else str(section.get("api_key") or "").strip()
    )
    if not api_key:
        return None
    api_base = (
        env_base.strip()
        if env_base is not None and env_base.strip()
        else str(section.get("api_base") or "https://api.themoviedb.org/3").strip()
    )
    return TMDBSettings(api_key=api_key, api_base=api_base.rstrip("/"))


def _parse_path_list_env(raw: str, name: str) -> tuple[Path, ...]:
    parts = [item.strip() for item in raw.replace("\r", "\n").replace("\n", ",").split(",")]
    paths = tuple(Path(item).expanduser() for item in parts if item)
    if not paths:
        raise ConfigurationFileError(f"{name} must contain at least one path")
    return paths


def load_settings_from_env() -> AppSettings:
    """Load application settings purely from STRMSYNC_* environment variables."""
    raw_sources = os.environ.get("STRMSYNC_SOURCE_ROOTS", "")
    raw_destinations = os.environ.get("STRMSYNC_DESTINATION_ROOTS", "")
    if not raw_sources.strip():
        raise ConfigurationFileError(
            "STRMSYNC_SOURCE_ROOTS must be set when not using settings.yaml"
        )
    if not raw_destinations.strip():
        raise ConfigurationFileError(
            "STRMSYNC_DESTINATION_ROOTS must be set when not using settings.yaml"
        )
    raw_db = os.environ.get("STRMSYNC_DATABASE_PATH", "").strip()
    database_path = Path(raw_db).expanduser() if raw_db else Path("data/strmsync.sqlite3")
    if not database_path.is_absolute():
        database_path = database_path.resolve(strict=False)
    return AppSettings(
        database_path=database_path,
        allowed_roots=AllowedRoots(
            source_roots=_parse_path_list_env(raw_sources, "STRMSYNC_SOURCE_ROOTS"),
            destination_roots=_parse_path_list_env(
                raw_destinations, "STRMSYNC_DESTINATION_ROOTS"
            ),
        ),
        auth=_load_auth({}),
        ai=_load_ai({}),
        tmdb=_load_tmdb({}),
    )


def load_settings_file(path: Path) -> AppSettings:
    """Load application-wide database and file-system security settings."""
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise ConfigurationFileError(f"cannot read settings file {path}: {error}") from error
    data = _as_mapping(raw, label="settings file")
    env_db = os.environ.get("STRMSYNC_DATABASE_PATH", "").strip()
    if env_db:
        database_path = Path(env_db).expanduser()
    else:
        database_path = Path(_required_string(data, "database_path")).expanduser()
    if not database_path.is_absolute():
        database_path = (path.parent / database_path).resolve(strict=False)

    env_sources = os.environ.get("STRMSYNC_SOURCE_ROOTS")
    env_destinations = os.environ.get("STRMSYNC_DESTINATION_ROOTS")
    source_roots = (
        _parse_path_list_env(env_sources, "STRMSYNC_SOURCE_ROOTS")
        if env_sources is not None and env_sources.strip()
        else _string_paths(data, "allowed_source_roots")
    )
    destination_roots = (
        _parse_path_list_env(env_destinations, "STRMSYNC_DESTINATION_ROOTS")
        if env_destinations is not None and env_destinations.strip()
        else _string_paths(data, "allowed_destination_roots")
    )
    return AppSettings(
        database_path=database_path,
        allowed_roots=AllowedRoots(
            source_roots=source_roots,
            destination_roots=destination_roots,
        ),
        auth=_load_auth(data),
        ai=_load_ai(data),
        tmdb=_load_tmdb(data),
    )


def load_app_settings(settings_path: Path | None = None) -> AppSettings:
    """Resolve settings from an explicit YAML file, STRMSYNC_SETTINGS, or environment variables."""
    if settings_path is not None:
        return load_settings_file(settings_path)
    env_settings_path = os.environ.get("STRMSYNC_SETTINGS", "").strip()
    if env_settings_path:
        return load_settings_file(Path(env_settings_path))
    if os.environ.get("STRMSYNC_SOURCE_ROOTS", "").strip() or os.environ.get(
        "STRMSYNC_DESTINATION_ROOTS", ""
    ).strip():
        return load_settings_from_env()
    default_file = Path("settings.yaml")
    if default_file.is_file():
        return load_settings_file(default_file)
    raise ConfigurationFileError(
        "no configuration found: set STRMSYNC_SOURCE_ROOTS and STRMSYNC_DESTINATION_ROOTS, "
        "or provide STRMSYNC_SETTINGS / settings.yaml"
    )
