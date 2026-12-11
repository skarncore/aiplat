from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from aiplat.codeintel import (
    CodeIndexRepository,
    CodeIntel,
    PythonAdapter,
    TypeScriptAdapter,
    reindex_project,
)

FIXTURE = Path(__file__).parent / "fixtures" / "python-mini"


def _prepare(tmp_path, repo, name: str = "inc") -> tuple[Path, object]:
    root = tmp_path / name
    shutil.copytree(FIXTURE, root)
    project = repo.create_project(name, str(root))
    first = reindex_project(repo.db, project.id, root)
    assert first["mode"] == "full"
    return root, project


def _rows(db, table: str, project_id: str, where: str = "", params=()):
    query = f"SELECT * FROM {table} WHERE project_id = ?"
    if where:
        query += f" AND {where}"
    return db.conn.execute(query, (project_id, *params)).fetchall()


def test_incremental_noop_does_not_run_adapter(tmp_path, repo, monkeypatch):
    root, project = _prepare(tmp_path, repo)
    before = CodeIndexRepository(repo.db).meta(project.id)
    assert before is not None

    def fail(*args, **kwargs):
        raise AssertionError("адаптер не должен запускаться без изменений")

    monkeypatch.setattr(PythonAdapter, "index", fail)
    monkeypatch.setattr(PythonAdapter, "index_files", fail)

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "noop"
    assert result["reused"] is True
    assert result["changes"] == {"changed": [], "deleted": [], "added": []}
    after = CodeIndexRepository(repo.db).meta(project.id)
    assert after is not None
    assert after.indexed_at == before.indexed_at
    assert after.files == before.files
    assert after.symbols == before.symbols


def test_noop_clears_stale_flag(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    with repo.db.transaction() as cur:
        cur.execute(
            "UPDATE index_meta SET stale = 1 WHERE project_id = ?", (project.id,)
        )

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "noop"
    assert result["stale"] is False
    assert CodeIntel(repo.db).status(project.id)["stale"] is False


def test_body_only_change_updates_only_changed_file(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    repo_index = CodeIndexRepository(repo.db)
    unchanged_before = _rows(
        repo.db, "code_files", project.id, "path = ?", ("pkg/helpers.py",)
    )[0]
    unchanged_symbols_before = _rows(
        repo.db, "code_symbols", project.id, "file_path = ?", ("pkg/helpers.py",)
    )
    before_meta = repo_index.meta(project.id)
    assert before_meta is not None

    target = root / "pkg" / "repo.py"
    source = target.read_text(encoding="utf-8")
    # Меняем только тело, набор символов остаётся прежним.
    target.write_text(
        source.replace("return cleaned", "return cleaned.upper()"),
        encoding="utf-8",
    )
    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "incremental"
    assert result["reused"] is False
    assert result["files_reindexed"] == 1
    assert result["changes"]["changed"] == ["pkg/repo.py"]
    assert result["files"] == before_meta.files
    assert result["symbols"] == before_meta.symbols

    unchanged_after = _rows(
        repo.db, "code_files", project.id, "path = ?", ("pkg/helpers.py",)
    )[0]
    assert unchanged_after["indexed_at"] == unchanged_before["indexed_at"]
    assert _rows(
        repo.db, "code_symbols", project.id, "file_path = ?", ("pkg/helpers.py",)
    ) == unchanged_symbols_before

    intel = CodeIntel(repo.db)
    callees = intel.callees(project.id, "pkg.repo.save")
    assert {item["callee"] for item in callees} == {"pkg.helpers.normalize", None}
    assert any(item["callee_hint"] == "cleaned.upper" for item in callees)
    assert intel.check_stale(project.id)["stale"] is False


def test_new_symbol_triggers_full_fallback(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    target = root / "pkg" / "helpers.py"
    target.write_text(
        target.read_text(encoding="utf-8") + "\n\ndef added():\n    return 1\n",
        encoding="utf-8",
    )

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "full"
    assert "изменился набор символов" in result["fallback_reason"]
    assert CodeIntel(repo.db).find_symbol(project.id, "added")


def test_added_and_deleted_files_trigger_full_fallback(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)

    (root / "pkg" / "new_mod.py").write_text(
        "def new_func():\n    return 1\n", encoding="utf-8"
    )
    added = reindex_project(repo.db, project.id, root)
    assert added["mode"] == "full"
    assert "добавлены или удалены файлы" in added["fallback_reason"]
    assert CodeIntel(repo.db).find_symbol(project.id, "new_func")

    (root / "pkg" / "helpers.py").unlink()
    deleted = reindex_project(repo.db, project.id, root)
    assert deleted["mode"] == "full"
    assert "добавлены или удалены файлы" in deleted["fallback_reason"]
    assert CodeIntel(repo.db).find_symbol(project.id, "normalize") == []


def test_syntax_error_falls_back_without_partial_graph(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    target = root / "pkg" / "repo.py"
    target.write_text("def broken(:\n    pass\n", encoding="utf-8")

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "full"
    assert "изменился набор символов" in result["fallback_reason"]
    assert result["diagnostics"]
    assert CodeIntel(repo.db).find_symbol(project.id, "save") == []


def test_adapter_without_incremental_uses_full(tmp_path, repo, monkeypatch):
    root, project = _prepare(tmp_path, repo)
    target = root / "pkg" / "repo.py"
    target.write_text(
        target.read_text(encoding="utf-8").replace(
            "return cleaned", "return cleaned.strip()"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(PythonAdapter, "supports_incremental", False)

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "full"
    assert "не поддерживает частичную" in result["fallback_reason"]


def test_force_full_reindexes_even_without_changes(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    before = CodeIndexRepository(repo.db).meta(project.id)
    assert before is not None

    result = reindex_project(repo.db, project.id, root, incremental=False)

    assert result["mode"] == "full"
    assert result["reused"] is False
    after = CodeIndexRepository(repo.db).meta(project.id)
    assert after is not None
    assert after.indexed_at >= before.indexed_at


def test_incremental_does_not_touch_other_project(tmp_path, repo):
    first_root, first = _prepare(tmp_path, repo, "first")
    second_root = tmp_path / "second"
    shutil.copytree(FIXTURE, second_root)
    second = repo.create_project("second", str(second_root))
    reindex_project(repo.db, second.id, second_root)

    other_before = CodeIndexRepository(repo.db).meta(second.id)
    assert other_before is not None
    (first_root / "pkg" / "repo.py").write_text(
        (first_root / "pkg" / "repo.py")
        .read_text(encoding="utf-8")
        .replace("return cleaned", "return cleaned.upper()"),
        encoding="utf-8",
    )

    result = reindex_project(repo.db, first.id, first_root)

    assert result["mode"] == "incremental"
    other_after = CodeIndexRepository(repo.db).meta(second.id)
    assert other_after is not None
    assert other_after.indexed_at == other_before.indexed_at
    assert other_after.files == other_before.files
    assert CodeIntel(repo.db).find_symbol(second.id, "save")


def test_incremental_preserves_symbol_knowledge(tmp_path, repo):
    from aiplat.memory import SqliteMemory

    root, project = _prepare(tmp_path, repo)
    memory = SqliteMemory(repo.db)
    saved = memory.add(
        project.id,
        "save нормализует значение",
        symbol_id="pkg.repo.save",
    )

    target = root / "pkg" / "repo.py"
    target.write_text(
        target.read_text(encoding="utf-8").replace(
            "return cleaned", "return cleaned.upper()"
        ),
        encoding="utf-8",
    )
    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "incremental"
    found = memory.search(project.id, symbol_id="pkg.repo.save")
    assert [item.id for item in found] == [saved.id]


def test_incremental_uses_context_with_src_layout(tmp_path, repo):
    root = tmp_path / "srcproj"
    package = root / "src" / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "util.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    (package / "main.py").write_text(
        "from .util import helper\n\n\ndef run():\n    return helper()\n",
        encoding="utf-8",
    )
    project = repo.create_project("srcproj", str(root))
    first = reindex_project(repo.db, project.id, root)
    assert first["mode"] == "full"
    assert first["files"] == 3

    (package / "util.py").write_text(
        "def helper():\n    return 2\n", encoding="utf-8"
    )
    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "incremental"
    assert result["changes"]["changed"] == ["src/app/util.py"]
    callees = CodeIntel(repo.db).callees(project.id, "app.main.run")
    assert [item["callee"] for item in callees] == ["app.util.helper"]


def test_source_roots_persist_through_full_reindex(tmp_path, repo):
    root = tmp_path / "roots"
    (root / "src" / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "app" / "core.py").write_text(
        "def run():\n    return 1\n", encoding="utf-8"
    )
    (root / "tests" / "test_core.py").write_text(
        "from app.core import run\n\n\ndef test_run():\n    assert run() == 1\n",
        encoding="utf-8",
    )
    project = repo.create_project("roots", str(root))

    first = reindex_project(
        repo.db, project.id, root, source_roots=["src", "tests"]
    )
    assert first["mode"] == "full"
    assert first["files"] == 3
    meta = CodeIndexRepository(repo.db).meta(project.id)
    assert meta is not None
    assert meta.extra["source_roots"] == ["src", "tests"]

    # Добавление файла форсирует полный проход без явных корней: сохранённый
    # набор должен остаться, иначе тесты молча выпадут из индекса.
    (root / "src" / "app" / "extra.py").write_text("VALUE = 1\n", encoding="utf-8")
    second = reindex_project(repo.db, project.id, root)

    assert second["mode"] == "full"
    assert second["files"] == 4
    paths = {row["path"] for row in _rows(repo.db, "code_files", project.id)}
    assert "tests/test_core.py" in paths
    assert "src/app/extra.py" in paths


def test_explicit_source_roots_replace_previous_set(tmp_path, repo):
    root = tmp_path / "roots-change"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "core.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (root / "tests" / "test_core.py").write_text(
        "from core import run\n\n\ndef test_run():\n    assert run() == 1\n",
        encoding="utf-8",
    )
    project = repo.create_project("roots-change", str(root))

    reindex_project(repo.db, project.id, root, source_roots=["src", "tests"])
    changed = reindex_project(repo.db, project.id, root, source_roots=["src"])

    assert changed["mode"] == "full"
    assert changed["files"] == 1
    meta = CodeIndexRepository(repo.db).meta(project.id)
    assert meta is not None
    assert meta.extra["source_roots"] == ["src"]


def test_signature_change_triggers_full_fallback(tmp_path, repo):
    root, project = _prepare(tmp_path, repo)
    target = root / "pkg" / "helpers.py"
    target.write_text(
        "def normalize(value, suffix=None):\n"
        "    return value.strip()\n",
        encoding="utf-8",
    )

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "full"
    assert "сигнатура" in result["fallback_reason"]


@pytest.mark.skipif(
    not TypeScriptAdapter().check()["ok"], reason="node/typescript недоступны"
)
def test_polyglot_stale_uses_per_adapter_scopes(tmp_path, repo):
    root = tmp_path / "poly-scope"
    (root / "src" / "app").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        "[project]\nname = \"poly-scope\"\n", encoding="utf-8"
    )
    (root / "src" / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "app" / "core.py").write_text(
        "def run():\n    return 1\n", encoding="utf-8"
    )
    (root / "web").mkdir()
    for index in range(5):
        (root / "web" / f"app{index}.ts").write_text(
            f"export function web{index}(): number {{ return {index} }}\n",
            encoding="utf-8",
        )
    (root / "docs").mkdir()
    (root / "docs" / "note.js").write_text(
        "function doc(): number { return 2 }\n", encoding="utf-8"
    )
    project = repo.create_project("poly-scope", str(root))

    first = reindex_project(repo.db, project.id, root)
    assert first["language"] == "polyglot"
    meta = CodeIndexRepository(repo.db).meta(project.id)
    assert meta is not None
    scopes = {item["language"]: item["roots"] for item in meta.extra["scopes"]}
    assert scopes["python"] == ["src"]
    assert scopes["typescript"] == ["."]

    intel = CodeIntel(repo.db)
    assert intel.check_stale(project.id)["stale"] is False

    # Новый Python-файл вне src не входит в область Python-адаптера и не
    # должен делать индекс устаревшим.
    (root / "tests").mkdir()
    (root / "tests" / "test_core.py").write_text(
        "def test_run():\n    assert True\n", encoding="utf-8"
    )
    after_new = intel.check_stale(project.id)
    assert after_new["stale"] is False
    assert after_new["added"] == []

    target = root / "web" / "app0.ts"
    target.write_text(
        target.read_text(encoding="utf-8") + "\n// note\n", encoding="utf-8"
    )
    second = reindex_project(repo.db, project.id, root)
    assert second["mode"] == "incremental"

    updated = CodeIndexRepository(repo.db).meta(project.id)
    assert updated is not None
    assert updated.extra["scopes"] == meta.extra["scopes"]
