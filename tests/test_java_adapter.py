from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from aiplat.codeintel import (
    AdapterUnavailable,
    CodeIndexRepository,
    CodeIntel,
    JavaAdapter,
    reindex_project,
)

FIXTURE = Path(__file__).parent / "fixtures" / "java-mini"

pytestmark = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")),
    reason="нужен JDK (java и javac)",
)

USER_SERVICE = "src/main/java/com/example/UserService.java"
CREATE_USER = "com.example.UserService#createUser(java.lang.String)"
REPO_SAVE = "com.example.Repository#save(java.lang.Object)"
IMPL_SAVE = "com.example.UserRepository#save(com.example.User)"


@pytest.fixture
def java_project(tmp_path, repo):
    root = tmp_path / "java-mini"
    shutil.copytree(FIXTURE, root)
    return repo.create_project("java-mini", str(root))


@pytest.fixture
def indexed(java_project, db, tmp_path):
    adapter = JavaAdapter(cache_dir=tmp_path / "cache")
    payload = adapter.index(java_project.root_path)
    meta = CodeIndexRepository(db).replace(java_project.id, payload)
    return payload, meta, CodeIntel(db)


def test_adapter_reports_readiness(tmp_path):
    check = JavaAdapter(cache_dir=tmp_path / "cache").check()
    assert check["ready"] is True
    assert Path(str(check["indexer_source"])).is_file()


def test_adapter_rejects_missing_root(tmp_path):
    with pytest.raises(AdapterUnavailable):
        JavaAdapter(cache_dir=tmp_path / "cache").index(tmp_path / "nope")


def test_index_finds_symbols_and_calls(indexed, java_project):
    payload, meta, intel = indexed

    assert payload.language == "java"
    assert payload.adapter == "jdk-compiler"
    assert meta.files == 5
    assert meta.symbols > 0
    assert meta.calls > 0
    assert meta.stale is False

    found = intel.find_symbol(java_project.id, "createUser")
    assert [item["id"] for item in found] == [CREATE_USER]
    assert found[0]["lines"][0] < found[0]["lines"][1]
    assert found[0]["file"].endswith("UserService.java")

    callees = intel.callees(java_project.id, CREATE_USER)
    callee_ids = {item["callee"] for item in callees}
    assert REPO_SAVE in callee_ids
    # new User(name) учитывается как вызов конструктора
    assert "com.example.User#<init>(java.lang.String)" in callee_ids
    # полиморфный вызов помечен как interface, а не как точный рантайм-таргет
    dispatch = {item["callee"]: item["dispatch"] for item in callees}
    assert dispatch[REPO_SAVE] == "interface"
    assert dispatch["com.example.User#<init>(java.lang.String)"] == "direct"

    callers = intel.callers(java_project.id, REPO_SAVE)
    assert [item["caller"] for item in callers] == [CREATE_USER]

    # Вложенный вызов new User(...) принадлежит createUser, а не внешнему save(...).
    constructors = intel.callers(java_project.id, "com.example.User#<init>(java.lang.String)")
    assert [item["caller"] for item in constructors] == [CREATE_USER]


def test_relations_use_erased_type_ids(indexed, java_project, db):
    rows = db.conn.execute(
        "SELECT to_id FROM code_relations WHERE project_id = ? AND kind = 'implements'",
        (java_project.id,),
    ).fetchall()

    assert {row["to_id"] for row in rows} == {"com.example.Repository"}


def test_dynamic_dispatch_is_not_overclaimed(indexed, java_project):
    _, _, intel = indexed

    # Статически доказать вызов реализации через интерфейс нельзя,
    # поэтому в callers реализации его быть не должно.
    assert intel.callers(java_project.id, IMPL_SAVE) == []

    callees = intel.callees(java_project.id, "com.example.Main#main(java.lang.String[])")
    assert CREATE_USER in {item["callee"] for item in callees}


def test_definition_by_position(indexed, java_project):
    _, _, intel = indexed

    symbol = intel.definition(java_project.id, USER_SERVICE, 12)
    assert symbol is not None
    assert symbol["name"] == "createUser"

    assert intel.definition(java_project.id, USER_SERVICE, 1) is None  # объявление package
    assert intel.definition(java_project.id, USER_SERVICE, 3)["name"] == "UserService"


def test_trace_builds_call_chain(indexed, java_project):
    _, _, intel = indexed

    trace = intel.trace(java_project.id, "com.example.Main#main(java.lang.String[])", depth=3)
    ids = {node["id"] for node in trace["nodes"]}
    assert "com.example.Main#main(java.lang.String[])" in ids
    assert CREATE_USER in ids
    assert REPO_SAVE in ids
    assert trace["truncated"] is False


def test_stale_ignores_java_files_outside_source_roots(indexed, java_project):
    _, _, intel = indexed
    root = Path(java_project.root_path)

    (root / "tools").mkdir()
    (root / "tools" / "Scratch.java").write_text("class Scratch {}\n", encoding="utf-8")

    # Посторонний файл вне индексируемых каталогов не делает индекс устаревшим.
    assert intel.check_stale(java_project.id)["stale"] is False

    extra = root / "src" / "main" / "java" / "com" / "example" / "Extra.java"
    extra.write_text("package com.example;\npublic class Extra {}\n", encoding="utf-8")

    changes = intel.check_stale(java_project.id)
    assert changes["stale"] is True
    assert "src/main/java/com/example/Extra.java" in changes["added"]


def test_clean_check_clears_stale_flag(indexed, java_project, db):
    _, _, intel = indexed
    with db.transaction() as cur:
        cur.execute("UPDATE index_meta SET stale = 1 WHERE project_id = ?", (java_project.id,))

    assert intel.status(java_project.id)["stale"] is True

    assert intel.check_stale(java_project.id)["stale"] is False
    # Флаг не «залипает»: успешная проверка снимает устаревание.
    assert intel.status(java_project.id)["stale"] is False


def test_stale_detection_and_reindex(indexed, java_project, db):
    _, _, intel = indexed
    service = Path(java_project.root_path) / USER_SERVICE

    assert intel.check_stale(java_project.id)["stale"] is False

    service.write_text(service.read_text(encoding="utf-8") + "\n// изменение\n", encoding="utf-8")
    changes = intel.check_stale(java_project.id)

    assert changes["stale"] is True
    assert USER_SERVICE in changes["changed"]
    assert intel.status(java_project.id)["stale"] is True

    adapter = JavaAdapter(cache_dir=Path(java_project.root_path).parent / "cache2")
    payload = adapter.index(java_project.root_path)
    CodeIndexRepository(db).replace(java_project.id, payload)

    assert intel.check_stale(java_project.id)["stale"] is False


def test_reindex_java_incremental_keeps_cross_file_calls(java_project, db):
    root = Path(java_project.root_path)
    first = reindex_project(db, java_project.id, root)
    assert first["mode"] == "full"
    assert reindex_project(db, java_project.id, root)["mode"] == "noop"

    main_before = db.conn.execute(
        "SELECT indexed_at FROM code_files WHERE project_id = ? AND path = ?",
        (java_project.id, "src/main/java/com/example/Main.java"),
    ).fetchone()

    service = root / USER_SERVICE
    service.write_text(
        service.read_text(encoding="utf-8") + "\n// изменение\n",
        encoding="utf-8",
    )
    again = reindex_project(db, java_project.id, root)

    assert again["mode"] == "incremental"
    assert again["files_reindexed"] == 1
    assert again["changes"]["changed"] == [USER_SERVICE]
    assert again["files"] == first["files"]

    intel = CodeIntel(db)
    callees = intel.callees(java_project.id, CREATE_USER)
    assert REPO_SAVE in {item["callee"] for item in callees}
    assert "com.example.User#<init>(java.lang.String)" in {
        item["callee"] for item in callees
    }
    callers = intel.callers(java_project.id, CREATE_USER)
    assert [item["caller"] for item in callers] == [
        "com.example.Main#main(java.lang.String[])"
    ]
    assert intel.check_stale(java_project.id)["stale"] is False

    main_after = db.conn.execute(
        "SELECT indexed_at FROM code_files WHERE project_id = ? AND path = ?",
        (java_project.id, "src/main/java/com/example/Main.java"),
    ).fetchone()
    assert main_after["indexed_at"] == main_before["indexed_at"]


def test_reindex_java_incremental_preserves_hierarchy_relation(java_project, db):
    root = Path(java_project.root_path)
    reindex_project(db, java_project.id, root)

    repository = root / "src/main/java/com/example/UserRepository.java"
    repository.write_text(
        repository.read_text(encoding="utf-8") + "\n// изменение\n",
        encoding="utf-8",
    )
    result = reindex_project(db, java_project.id, root)

    assert result["mode"] == "incremental"
    rows = db.conn.execute(
        "SELECT to_id FROM code_relations WHERE project_id = ? AND kind = 'implements'",
        (java_project.id,),
    ).fetchall()
    assert {row["to_id"] for row in rows} == {"com.example.Repository"}


def test_reindex_java_structural_change_uses_full(java_project, db):
    root = Path(java_project.root_path)
    reindex_project(db, java_project.id, root)

    service = root / USER_SERVICE
    service.write_text(
        service.read_text(encoding="utf-8")
        + "\n    public void extra() {\n    }\n",
        encoding="utf-8",
    )
    result = reindex_project(db, java_project.id, root)

    assert result["mode"] == "full"
    assert "набор символов" in result["fallback_reason"]


def test_reindex_java_hierarchy_change_uses_full(java_project, db):
    root = Path(java_project.root_path)
    reindex_project(db, java_project.id, root)

    repository = root / "src/main/java/com/example/UserRepository.java"
    repository.write_text(
        repository.read_text(encoding="utf-8").replace(
            "implements Repository<User>",
            "implements Repository<User>, java.io.Serializable",
        ),
        encoding="utf-8",
    )
    result = reindex_project(db, java_project.id, root)

    assert result["mode"] == "full"
    assert result["fallback_reason"] == "изменилась иерархия классов"


def test_reindex_java_modifier_change_uses_full(java_project, db):
    root = Path(java_project.root_path)
    reindex_project(db, java_project.id, root)

    repository = root / "src/main/java/com/example/UserRepository.java"
    repository.write_text(
        repository.read_text(encoding="utf-8").replace(
            "public void save(User item)",
            "public final void save(User item)",
        ),
        encoding="utf-8",
    )
    result = reindex_project(db, java_project.id, root)

    assert result["mode"] == "full"
    assert "модификаторы" in result["fallback_reason"]


def test_single_module_build_file_invalidates_index(tmp_path, repo, db):
    root = tmp_path / "java-mini"
    shutil.copytree(FIXTURE, root)
    (root / "pom.xml").write_text(
        "<project><artifactId>java-mini</artifactId></project>\n",
        encoding="utf-8",
    )
    project = repo.create_project("java-mini-build", str(root))

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
    assert {item["path"] for item in payload.files} >= {"pom.xml"}
    CodeIndexRepository(db).replace(project.id, payload)

    assert CodeIntel(db).check_stale(project.id)["stale"] is False
    (root / "pom.xml").write_text(
        "<project><artifactId>java-mini</artifactId><!-- changed --></project>\n",
        encoding="utf-8",
    )
    assert CodeIntel(db).check_stale(project.id)["stale"] is True

    result = reindex_project(db, project.id, root)
    assert result["mode"] == "full"
    assert result["files"] == 6


def test_new_build_file_invalidates_index(tmp_path, repo, db):
    root = tmp_path / "java-mini"
    shutil.copytree(FIXTURE, root)
    project = repo.create_project("java-mini-new-build", str(root))

    payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
    meta = CodeIndexRepository(db).replace(project.id, payload)
    assert "pom.xml" not in {item["path"] for item in payload.files}
    assert meta.extra["watch_dirs"] == ["."]
    assert "pom.xml" in meta.extra["watch_names"]
    assert CodeIntel(db).check_stale(project.id)["stale"] is False

    (root / "pom.xml").write_text(
        "<project><artifactId>java-mini</artifactId></project>\n",
        encoding="utf-8",
    )
    changes = CodeIntel(db).check_stale(project.id)
    assert changes["stale"] is True
    assert changes["added"] == ["pom.xml"]

    result = reindex_project(db, project.id, root)
    assert result["mode"] == "full"
    assert result["changes"]["added"] == ["pom.xml"]
    assert result["files"] == 6
    assert CodeIntel(db).check_stale(project.id)["stale"] is False
