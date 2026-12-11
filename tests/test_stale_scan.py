from __future__ import annotations

from pathlib import Path

from aiplat import Database
from aiplat.codeintel.python import PythonAdapter
from aiplat.codeintel.store import CodeIndexRepository, _walk_sources
from aiplat.tasks import TaskRepository


def test_walk_sources_does_not_enter_dependency_dirs(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    for skipped in ("node_modules", "target", ".git"):
        directory = tmp_path / skipped
        directory.mkdir()
        (directory / "hidden.py").write_text("x = 1\n", encoding="utf-8")

    found = {
        path.relative_to(tmp_path).as_posix()
        for path in _walk_sources(tmp_path, {".py"})
    }

    assert found == {"src/app.py"}


def test_changed_files_does_not_write_when_nothing_changed(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")

    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).create_project("app", str(root))
        payload = PythonAdapter().index(root)
        repo = CodeIndexRepository(db)
        repo.replace(project.id, payload)

        before = db.conn.total_changes
        repo.changed_files(project.id)
        after = db.conn.total_changes
        assert after == before

        (root / "new.py").write_text("y = 2\n", encoding="utf-8")
        changes = repo.changed_files(project.id)
        assert "new.py" in changes["added"]
        assert repo.meta(project.id).stale is True
    finally:
        db.close()


def _indexed_project(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    db = Database(root / ".aiplat" / "state.db")
    project = TaskRepository(db).create_project("app", str(root))
    repo = CodeIndexRepository(db)
    repo.replace(project.id, PythonAdapter().index(root))
    return root, db, project, repo


def test_changed_files_skips_hash_when_stat_matches(tmp_path: Path, monkeypatch) -> None:
    import aiplat.codeintel.store as store_module

    root, db, project, repo = _indexed_project(tmp_path)
    try:
        def fail(_path):
            raise AssertionError("неизменённый файл не должен хэшироваться")

        monkeypatch.setattr(store_module, "_hash_file", fail)
        changes = repo.changed_files(project.id)
        assert changes == {"changed": [], "deleted": [], "added": []}
    finally:
        db.close()


def test_changed_files_detects_same_size_edit(tmp_path: Path) -> None:
    import os

    root, db, project, repo = _indexed_project(tmp_path)
    try:
        path = root / "app.py"
        path.write_text("x = 2\n", encoding="utf-8")
        os.utime(path, (1_700_000_000, 1_700_000_000))
        changes = repo.changed_files(project.id)
        assert changes["changed"] == ["app.py"]
    finally:
        db.close()


def test_changed_files_backfills_mtime_for_old_rows(tmp_path: Path, monkeypatch) -> None:
    import aiplat.codeintel.store as store_module

    root, db, project, repo = _indexed_project(tmp_path)
    try:
        db.conn.execute("UPDATE code_files SET mtime = NULL")
        repo.changed_files(project.id)
        mtime = db.conn.execute(
            "SELECT mtime FROM code_files WHERE project_id = ?", (project.id,)
        ).fetchone()["mtime"]
        assert mtime is not None

        def fail(_path):
            raise AssertionError("после backfill хэширование не нужно")

        monkeypatch.setattr(store_module, "_hash_file", fail)
        assert repo.changed_files(project.id) == {
            "changed": [],
            "deleted": [],
            "added": [],
        }
    finally:
        db.close()
