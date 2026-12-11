from __future__ import annotations

from aiplat.codeintel import CodeIntel, IndexMeta, reindex_project
from aiplat.codeintel.reindex import _classpath_still_valid


class _FakeIndexRepo:
    def __init__(self, changed=(), deleted=()):
        self._changed = list(changed)
        self._deleted = list(deleted)

    def changed_files(self, project_id, *, include_new=False):
        return {
            "changed": self._changed,
            "deleted": self._deleted,
            "added": [],
        }


def _meta(watch_names):
    return IndexMeta(
        project_id="prj_test",
        language="java",
        adapter="java",
        root=".",
        indexed_at="",
        files=0,
        symbols=0,
        calls=0,
        unresolved_calls=0,
        stale=False,
        extra={"watch_names": list(watch_names)},
    )


def test_reindex_persists_explicit_classpath(tmp_path, repo):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    project = repo.create_project("project", str(root))
    classpath = [str(tmp_path / "lib" / "fake.jar")]

    first = reindex_project(
        repo.db,
        project.id,
        root,
        language="python",
        classpath=classpath,
    )
    assert first["language"] == "python"
    assert CodeIntel(repo.db).status(project.id)["classpath"] == classpath

    # Полный проход без явного classpath должен переиспользовать сохранённый
    # набор, иначе авто-reindex снова теряет внешние jar.
    second = reindex_project(repo.db, project.id, root, language="python")
    assert second["language"] == "python"
    assert CodeIntel(repo.db).status(project.id)["classpath"] == classpath


def test_classpath_invalidated_by_build_file_change():
    meta = _meta(["pom.xml", "build.gradle"])

    assert _classpath_still_valid(_FakeIndexRepo(changed=["pom.xml"]), "prj", meta) is False
    assert _classpath_still_valid(_FakeIndexRepo(deleted=["build.gradle"]), "prj", meta) is False
    assert _classpath_still_valid(_FakeIndexRepo(changed=["src/App.java"]), "prj", meta) is True
    assert _classpath_still_valid(_FakeIndexRepo(), "prj", meta) is True


def test_classpath_valid_when_watch_names_empty():
    meta = _meta([])
    assert _classpath_still_valid(_FakeIndexRepo(changed=["pom.xml"]), "prj", meta) is True
