"""SQLite connection policy tests."""

from sqlalchemy import Engine


def test_sqlite_pragmas_are_enabled(database_engine: Engine) -> None:
    with database_engine.connect() as connection:
        foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
        busy_timeout = connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
        journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar_one()

    assert foreign_keys == 1
    assert busy_timeout == 5000
    assert journal_mode == "wal"
