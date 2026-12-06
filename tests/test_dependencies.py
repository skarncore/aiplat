from __future__ import annotations

from aiplat.codeintel import CodeIntel

NOW = "2026-01-01T00:00:00+00:00"


def _file(db, project_id: str, path: str, module: str) -> None:
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO code_files(project_id, path, language, module, hash, size, indexed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project_id, path, "java", module, "hash", 1, NOW),
        )


def _relation(db, project_id: str, source: str, target: str, kind: str = "import") -> None:
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO code_relations(project_id, from_id, to_id, kind, file_path, line) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (project_id, source, target, kind, None, 1),
        )


def test_module_dependencies_split_outgoing_and_incoming(db, project):
    intel = CodeIntel(db)
    core = "file:core/src/main/java/A.java"
    app = "file:app/src/main/java/B.java"

    _file(db, project.id, "core/src/main/java/A.java", "core")
    _file(db, project.id, "app/src/main/java/B.java", "app")
    _relation(db, project.id, core, "external.Library")
    _relation(db, project.id, app, core)

    result = intel.dependencies(project.id, module="core")

    assert [edge["to"] for edge in result["outgoing"]] == ["external.Library"]
    assert [edge["from"] for edge in result["incoming"]] == [app]
    assert result["scope"] == {"file": None, "module": "core"}


def test_file_dependencies_exclude_unrelated(db, project):
    intel = CodeIntel(db)
    _file(db, project.id, "a/A.java", "root")
    _file(db, project.id, "b/B.java", "root")
    _relation(db, project.id, "file:a/A.java", "external.One")
    _relation(db, project.id, "file:b/B.java", "external.Two")

    result = intel.dependencies(project.id, file_path="a/A.java")

    assert [edge["to"] for edge in result["outgoing"]] == ["external.One"]
    assert result["incoming"] == []
