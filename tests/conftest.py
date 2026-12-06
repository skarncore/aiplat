from __future__ import annotations

import pytest

from aiplat import Database, TaskRepository


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "state.db")
    yield database
    database.close()


@pytest.fixture
def repo(db):
    return TaskRepository(db)


@pytest.fixture
def project(repo, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return repo.create_project("demo", str(root))
