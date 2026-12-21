"""SQLAlchemy Unit of Work transaction tests."""

from pathlib import Path

import pytest

from strmsync.infrastructure.database import (
    Base,
    SqlAlchemyUnitOfWorkFactory,
    create_session_factory,
    create_sqlite_engine,
)
from tests.integration.database.helpers import make_task


def test_unit_of_work_requires_commit(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "uow.sqlite3")
    Base.metadata.create_all(engine)
    factory = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    try:
        with factory() as unit_of_work:
            unit_of_work.tasks.save(make_task(task_key="rolled-back"))

        with factory() as unit_of_work:
            assert unit_of_work.tasks.list() == ()

        with factory() as unit_of_work:
            unit_of_work.tasks.save(make_task(task_key="committed"))
            unit_of_work.commit()

        with factory() as unit_of_work:
            assert unit_of_work.tasks.get_by_key("committed") is not None
    finally:
        engine.dispose()


def test_unit_of_work_rolls_back_on_exception(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "uow-error.sqlite3")
    Base.metadata.create_all(engine)
    factory = SqlAlchemyUnitOfWorkFactory(create_session_factory(engine))
    try:
        with pytest.raises(RuntimeError, match="stop"), factory() as unit_of_work:
            unit_of_work.tasks.save(make_task(task_key="failed"))
            raise RuntimeError("stop")
        with factory() as unit_of_work:
            assert unit_of_work.tasks.list() == ()
    finally:
        engine.dispose()
