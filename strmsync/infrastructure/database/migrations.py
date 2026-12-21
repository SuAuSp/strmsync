"""Programmatic Alembic entry points used by the CLI and tests."""

from pathlib import Path

from alembic import command
from alembic.config import Config


def _project_root() -> Path:
    package_root = Path(__file__).resolve().parents[3]
    if (package_root / "alembic.ini").is_file():
        return package_root
    cwd = Path.cwd()
    if (cwd / "alembic.ini").is_file():
        return cwd
    return package_root


def _config(database_path: Path) -> Config:
    project_root = _project_root()
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "migrations"))
    absolute = database_path.expanduser().resolve(strict=False)
    absolute.parent.mkdir(parents=True, exist_ok=True)
    database_url = f"sqlite+pysqlite:///{absolute}".replace("%", "%%")
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def upgrade_database(database_path: Path, revision: str = "head") -> None:
    command.upgrade(_config(database_path), revision)


def downgrade_database(database_path: Path, revision: str = "base") -> None:
    command.downgrade(_config(database_path), revision)


def check_database_schema(database_path: Path) -> None:
    """Fail if ORM metadata would require an additional migration."""
    command.check(_config(database_path))
