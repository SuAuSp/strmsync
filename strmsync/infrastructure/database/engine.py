"""SQLite engine and transaction helpers."""

import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

SessionFactory = sessionmaker[Session]


def _harden_sqlite_permissions(database_path: Path) -> None:
    """Restrict SQLite database files to owner-only access on POSIX hosts."""
    if os.name == "nt":
        return
    for candidate in (
        database_path,
        database_path.with_name(f"{database_path.name}-wal"),
        database_path.with_name(f"{database_path.name}-shm"),
    ):
        if candidate.exists():
            with suppress(OSError):
                candidate.chmod(0o600)


def create_sqlite_engine(path: Path, *, echo: bool = False) -> Engine:
    """Create a SQLite engine with the project's safety and concurrency settings."""
    database_path = path.expanduser().resolve(strict=False)
    created_parent = not database_path.parent.exists()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    if created_parent and os.name != "nt":
        with suppress(OSError):
            database_path.parent.chmod(0o700)
    engine = create_engine(f"sqlite+pysqlite:///{database_path}", echo=echo)

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()
        _harden_sqlite_permissions(database_path)

    return engine


def create_session_factory(engine: Engine) -> SessionFactory:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: SessionFactory) -> Iterator[Session]:
    """Commit a unit of work, rolling it back if any operation fails."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
