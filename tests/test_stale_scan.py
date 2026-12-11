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
