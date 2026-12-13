from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from aiplat.codeintel import (
    CodeIndexRepository,
    CodeIntel,
    TypeScriptAdapter,
    detect_language,
    detect_languages,
    reindex_project,
)
from aiplat.codeintel.typescript import find_typescript

FIXTURES = Path(__file__).parent / "fixtures"
TS_MINI = FIXTURES / "ts-mini"
REACT_MINI = FIXTURES / "ts-react"
PY_MINI = FIXTURES / "python-mini"


def _ts_available() -> bool:
    return bool(TypeScriptAdapter().check()["ok"])


def test_typescript_fixture_is_self_contained():
    assert (TS_MINI / "tsconfig.json").is_file()
    assert (TS_MINI / "src" / "app.ts").is_file()


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_typescript_adapter_indexes_symbols_and_calls(tmp_path):
    root = tmp_path / "ts"
    shutil.copytree(TS_MINI, root)

    payload = TypeScriptAdapter().index(root)

    ids = {symbol.id for symbol in payload.symbols}
    assert payload.files
    assert "src/service#Service" in ids
    assert "src/service#Service.save()" in ids
    assert "src/app#run()" in ids

    calls = {(call.caller_id, call.callee_id) for call in payload.calls}
    assert ("src/app#run()", "src/service#createService()") in calls
    assert ("src/app#run()", "src/service#Service.save()") in calls

    relations = {(item.from_id, item.to_id, item.kind) for item in payload.relations}
    assert ("file:src/app.ts", "file:src/service.ts", "import") in relations


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_typescript_external_calls_are_classified(tmp_path):
    root = tmp_path / "ts-ext"
    (root / "src").mkdir(parents=True)
    (root / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true}}', encoding="utf-8"
    )
    (root / "src" / "app.ts").write_text(
        "function local(): number { return 1 }\n"
        "export function run(): string {\n"
        "  local()\n"
        "  return JSON.stringify({ a: 1 })\n"
        "}\n",
        encoding="utf-8",
    )

    payload = TypeScriptAdapter().index(root)

    by_hint = {
        call.callee_hint: call.resolution
        for call in payload.calls
        if call.callee_hint is not None
    }
    assert by_hint.get("JSON.stringify") == "external"
    assert any(call.resolution == "exact" for call in payload.calls)


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_react_renders_and_hooks(tmp_path):
    root = tmp_path / "ts-react"
    shutil.copytree(REACT_MINI, root)

    payload = TypeScriptAdapter().index(root)

    names = {symbol.id: symbol.name for symbol in payload.symbols}
    renders = {
        (names.get(item.from_id), names.get(item.to_id))
        for item in payload.relations
        if item.kind == "renders"
    }
    assert renders == {("Card", "Button"), ("Panel", "Card")}

    hooks = {
        (names.get(item.from_id), names.get(item.to_id))
        for item in payload.relations
        if item.kind == "hook"
    }
    assert hooks == {("Card", "useThing")}


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_react_relations_are_queryable(tmp_path, repo):
    root = tmp_path / "ts-react"
    shutil.copytree(REACT_MINI, root)
    project = repo.create_project("ts-react", str(root))
    CodeIndexRepository(repo.db).replace(project.id, TypeScriptAdapter().index(root))

    intel = CodeIntel(repo.db)
    card = intel.find_symbol(project.id, "Card", kind="function")[0]["id"]
    button = intel.find_symbol(project.id, "Button", kind="function")[0]["id"]

    outgoing = intel.relations(project.id, card, "out")
    assert {item["kind"] for item in outgoing} == {"renders", "hook"}
    assert {item["id"] for item in outgoing} >= {button}

    incoming = intel.relations(project.id, button, "in")
    assert card in {item["id"] for item in incoming}


def test_detects_polyglot_project(tmp_path):
    root = tmp_path / "mixed"
    shutil.copytree(PY_MINI, root / "backend")
    frontend = root / "frontend" / "src"
    frontend.mkdir(parents=True)
    (root / "frontend" / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true}}', encoding="utf-8"
    )
    for index in range(5):
        (frontend / f"mod{index}.ts").write_text(
            f"export function run{index}(): number {{ return {index} }}\n",
            encoding="utf-8",
        )

    assert detect_language(root) == "polyglot"
    assert set(detect_languages(root)) == {"python", "typescript"}


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_multi_adapter_merges_python_and_typescript(tmp_path, repo):
    root = tmp_path / "mixed"
    shutil.copytree(PY_MINI, root / "backend")
    frontend = root / "frontend" / "src"
    frontend.mkdir(parents=True)
    (root / "frontend" / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true, "jsx": "preserve"}}',
        encoding="utf-8",
    )
    for index in range(5):
        (frontend / f"mod{index}.ts").write_text(
            f"export function run{index}(): number {{ return {index} }}\n",
            encoding="utf-8",
        )
    project = repo.create_project("mixed", str(root))

    result = reindex_project(repo.db, project.id, root)

    assert result["language"] == "polyglot"
    assert result["adapter"] == "multi"
    assert result["files"] >= 10
    languages = {
        row["language"]
        for row in repo.db.conn.execute(
            "SELECT DISTINCT language FROM code_symbols WHERE project_id = ?",
            (project.id,),
        )
    }
    assert {"python", "typescript"} <= languages
    found = CodeIntel(repo.db).find_symbol(project.id, "run0")
    assert found and found[0]["language"] == "typescript"


def test_typescript_check_reports_available_binary():
    check = TypeScriptAdapter().check()
    assert "node" in check
    assert "script" in check
    if check["ok"]:
        assert find_typescript(Path.cwd()) is not None


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_typescript_respects_source_roots(tmp_path):
    root = tmp_path / "ts-scope"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "app.ts").write_text(
        "export function run(): number { return 1 }\n", encoding="utf-8"
    )
    (root / "docs" / "note.js").write_text(
        "function doc(): number { return 2 }\n", encoding="utf-8"
    )

    payload = TypeScriptAdapter().index(root, source_roots=["src"])

    assert payload.source_roots == ["src"]
    assert {item["path"] for item in payload.files} == {"src/app.ts"}
    assert all(not symbol.file_path.startswith("docs/") for symbol in payload.symbols)


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_typescript_config_is_not_a_source_file(tmp_path):
    root = tmp_path / "ts-config"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.ts").write_text("export const value = 1\n", encoding="utf-8")
    (root / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true}}', encoding="utf-8"
    )

    payload = TypeScriptAdapter().index(root)

    assert "tsconfig.json" not in {item["path"] for item in payload.files}


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_auto_switches_python_to_polyglot(tmp_path, repo):
    root = tmp_path / "grow"
    shutil.copytree(PY_MINI, root / "backend")
    frontend = root / "frontend" / "src"
    frontend.mkdir(parents=True)
    for index in range(5):
        (frontend / f"mod{index}.ts").write_text(
            f"export function run{index}(): number {{ return {index} }}\n",
            encoding="utf-8",
        )
    project = repo.create_project("grow", str(root))

    first = reindex_project(repo.db, project.id, root, language="python")
    assert first["language"] == "python"

    second = reindex_project(repo.db, project.id, root)
    assert second["language"] == "polyglot"
    assert second["adapter"] == "multi"


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_typescript_incremental_body_change(tmp_path, repo):
    root = tmp_path / "inc"
    shutil.copytree(TS_MINI, root)
    project = repo.create_project("inc", str(root))

    first = reindex_project(repo.db, project.id, root)
    assert first["language"] == "typescript"

    target = root / "src" / "app.ts"
    target.write_text(target.read_text(encoding="utf-8") + "\n// note\n", encoding="utf-8")

    second = reindex_project(repo.db, project.id, root)

    assert second["mode"] == "incremental"
    assert second["files_reindexed"] == 1
    assert second["stale"] is False
    found = CodeIntel(repo.db).find_symbol(project.id, "run")
    assert any(item["file"] == "src/app.ts" for item in found)


@pytest.mark.skipif(not _ts_available(), reason="node/typescript недоступны")
def test_polyglot_incremental_ts_change(tmp_path, repo):
    root = tmp_path / "poly"
    shutil.copytree(PY_MINI, root / "backend")
    frontend = root / "frontend" / "src"
    frontend.mkdir(parents=True)
    for index in range(5):
        (frontend / f"mod{index}.ts").write_text(
            f"export function run{index}(): number {{ return {index} }}\n",
            encoding="utf-8",
        )
    project = repo.create_project("poly", str(root))

    first = reindex_project(repo.db, project.id, root)
    assert first["language"] == "polyglot"

    target = frontend / "mod0.ts"
    target.write_text(target.read_text(encoding="utf-8") + "\n// note\n", encoding="utf-8")
    second = reindex_project(repo.db, project.id, root)

    assert second["language"] == "polyglot"
    assert second["mode"] == "incremental"
    assert second["files_reindexed"] == 1
