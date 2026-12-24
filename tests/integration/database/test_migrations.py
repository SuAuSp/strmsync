"""Alembic upgrade and downgrade tests against a temporary database."""

from pathlib import Path

from sqlalchemy import inspect, text

from strmsync.infrastructure.database import (
    check_database_schema,
    create_sqlite_engine,
    downgrade_database,
    upgrade_database,
)


def test_migrations_upgrade_downgrade_and_upgrade_again(tmp_path: Path) -> None:
    database = tmp_path / "migration.sqlite3"

    upgrade_database(database)
    engine = create_sqlite_engine(database)
    assert "tasks" in inspect(engine).get_table_names()
    assert "sync_runs" in inspect(engine).get_table_names()
    assert "task_schedules" in inspect(engine).get_table_names()
    assert "admin_accounts" in inspect(engine).get_table_names()
    assert "ai_preferences" in inspect(engine).get_table_names()
    rule_columns = {column["name"] for column in inspect(engine).get_columns("naming_rules")}
    assert "version_key" in rule_columns
    target_columns = {column["name"] for column in inspect(engine).get_columns("managed_targets")}
    assert "rendered_content" in target_columns
    task_columns = {column["name"] for column in inspect(engine).get_columns("tasks")}
    assert "overwrite_existing" in task_columns
    assert "companion_cleanup_suffixes" in task_columns
    engine.dispose()
    check_database_schema(database)

    downgrade_database(database)
    engine = create_sqlite_engine(database)
    assert "tasks" not in inspect(engine).get_table_names()
    engine.dispose()

    upgrade_database(database)
    engine = create_sqlite_engine(database)
    assert "managed_targets" in inspect(engine).get_table_names()
    engine.dispose()


def test_rule_version_migration_preserves_legacy_rules(tmp_path: Path) -> None:
    database = tmp_path / "legacy.sqlite3"
    upgrade_database(database, "20260909_02")
    engine = create_sqlite_engine(database)
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO tasks
                (id, task_key, source_root, destination_root, first_episode,
                 last_episode, create_destination_if_missing, created_at, updated_at)
                VALUES (1, 'legacy', '/source', '/target', 1, NULL, 0,
                        '2026-09-09 00:00:00', '2026-09-09 00:00:00')"""
            )
        )
        connection.execute(
            text(
                """INSERT INTO naming_rules
                (task_id, position, rule_key, source_pattern, output_kind,
                 target_suffix, destination_template, episode_offset, priority)
                VALUES (1, 0, 'video', '(\\d+)', 'strm', '.strm',
                        'S01E%02d', 0, 100)"""
            )
        )
    engine.dispose()

    upgrade_database(database)
    engine = create_sqlite_engine(database)
    with engine.connect() as connection:
        version_key = connection.scalar(text("SELECT version_key FROM naming_rules"))
    assert version_key == ""
    engine.dispose()
