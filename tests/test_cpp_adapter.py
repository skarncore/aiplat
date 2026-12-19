from __future__ import annotations

import shutil
from pathlib import Path

from aiplat.codeintel import (
    CodeIndexRepository,
    CodeIntel,
    CppAdapter,
    detect_language,
    detect_languages,
    reindex_project,
)
from aiplat.codeintel.multi import MultiAdapter
from aiplat.codeintel.registry import build_adapter, count_sources, source_count_for

FIXTURES = Path(__file__).parent / "fixtures"
CPP_MINI = FIXTURES / "cpp-mini"


def _prepare(tmp_path, repo, fixture: str = "cpp-mini"):
    root = tmp_path / fixture
    shutil.copytree(FIXTURES / fixture, root)
    project = repo.create_project(fixture, str(root))
    payload = CppAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)
    return root, project, payload


def _ids(payload):
    return {symbol.id for symbol in payload.symbols}


def test_detect_cpp_project(tmp_path):
    root = tmp_path / "cpp-mini"
    shutil.copytree(CPP_MINI, root)

    counts = count_sources(root)
    assert counts["cpp"] == 4
    assert counts["java"] == 0
    assert detect_language(root) == "cpp"
    assert detect_languages(root) == ["cpp"]
    assert source_count_for({"cpp": 4}, "cpp") == 4
    adapter = build_adapter("cpp")
    assert adapter.language == "cpp"
    assert adapter.check()["ok"] is True


def test_index_builds_cpp_symbols(tmp_path, repo):
    _, project, payload = _prepare(tmp_path, repo)

    assert payload.language == "cpp"
    assert payload.adapter == "cpp-heuristic"
    assert payload.note and "C/C++" in payload.note
    assert {item["path"] for item in payload.files} == {
        "include/math.hpp",
        "src/legacy.c",
        "src/main.cpp",
        "src/math.cpp",
    }
    ids = _ids(payload)
    assert {
        "demo",
        "demo.Calculator",
        "demo.Calculator.Calculator",
        "demo.Calculator.add",
        "demo.Calculator.value",
        "demo.Calculator.base_",
        "demo.Scientific",
        "demo.Scientific.square",
        "demo.twice",
        "main.helper",
        "main.main",
        "legacy.Point",
        "legacy.Point.x",
        "legacy.Point.y",
        "legacy.point_sum",
    } <= ids
    by_id = {symbol.id: symbol for symbol in payload.symbols}
    assert by_id["demo"].kind == "namespace"
    assert by_id["demo.Calculator"].kind == "class"
    assert by_id["demo.Calculator.base_"].kind == "field"
    assert by_id["demo.Calculator.add"].kind == "method"
    assert by_id["demo.Calculator.Calculator"].kind == "constructor"
    assert by_id["legacy.Point"].kind == "struct"
    assert by_id["legacy.point_sum"].kind == "function"
    assert by_id["main.main"].start_line == 8
    assert by_id["main.main"].end_line >= 12

    stored = CodeIndexRepository(repo.db).meta(project.id)
    assert stored is not None
    assert stored.language == "cpp"


def test_cpp_relations_and_calls(tmp_path, repo):
    _, project, payload = _prepare(tmp_path, repo)

    relations = {(item.kind, item.from_id, item.to_id) for item in payload.relations}
    assert ("import", "file:src/main.cpp", "file:include/math.hpp") in relations
    assert ("import", "file:src/math.cpp", "file:include/math.hpp") in relations
    assert ("extends", "demo.Scientific", "demo.Calculator") in relations

    main_calls = {
        (item.callee_id, item.resolution)
        for item in payload.calls
        if item.caller_id == "main.main"
    }
    assert main_calls >= {
        ("demo.Calculator.Calculator", "exact"),
        ("demo.Calculator.add", "exact"),
        ("demo.twice", "exact"),
        ("main.helper", "exact"),
    }

    intel = CodeIntel(repo.db)
    callers = intel.callers(project.id, "demo.twice")
    assert [item["caller"] for item in callers] == ["main.main"]
    callees = intel.callees(project.id, "main.main")
    assert {item["callee"] for item in callees} >= {
        "demo.Calculator.Calculator",
        "demo.Calculator.add",
        "demo.twice",
        "main.helper",
    }
    symbol = intel.definition(project.id, "src/main.cpp", 10)
    assert symbol is not None
    assert symbol["id"] == "main.main"


def test_index_files_is_incremental(tmp_path, repo):
    root = tmp_path / "cpp-mini"
    shutil.copytree(CPP_MINI, root)
    project = repo.create_project("cpp-mini", str(root))
    first = reindex_project(repo.db, project.id, root)
    assert first["language"] == "cpp"
    assert first["mode"] == "full"
    again = reindex_project(repo.db, project.id, root)
    assert again["language"] == "cpp"
    assert again["mode"] == "noop"

    adapter = CppAdapter()
    full = adapter.index(root)
    payload = adapter.index_files(root, ["src/main.cpp"], context=full.symbols)
    assert {item["path"] for item in payload.files} == {"src/main.cpp"}
    assert {"main.main", "main.helper", "file:src/main.cpp"} <= _ids(payload)
    assert any(
        call.caller_id == "main.main" and call.callee_id == "demo.twice"
        for call in payload.calls
    )


def test_docs_project_switches_to_cpp_and_needs_reindex(tmp_path, repo):
    from aiplat.mcp_server import _needs_reindex

    root = tmp_path / "grow-cpp"
    root.mkdir()
    (root / "README.md").write_text("# Документ\n", encoding="utf-8")
    project = repo.create_project("grow-cpp", str(root))
    assert reindex_project(repo.db, project.id, root)["mode"] == "docs"

    (root / "main.cpp").write_text(
        "int main() {\n    return 0;\n}\n", encoding="utf-8"
    )
    status = {"indexed": True, "mode": "docs", "files": 0, "language": "none"}
    assert _needs_reindex(repo.db, project.id, root, status) is True
    result = reindex_project(repo.db, project.id, root)
    assert result["language"] == "cpp"
    assert result["files"] == 1
    assert result["mode"] == "full"


def test_polyglot_merges_cpp_and_python(tmp_path):
    root = tmp_path / "mixed-cpp"
    shutil.copytree(CPP_MINI, root)
    (root / "pyproject.toml").write_text("[project]\nname = 'mixed-cpp'\n")
    for index in range(5):
        (root / f"module{index}.py").write_text(
            f"def function{index}() -> int:\n    return {index}\n",
            encoding="utf-8",
        )

    assert set(detect_languages(root)) == {"cpp", "python"}
    payload = MultiAdapter().index(root)
    assert payload.language == "polyglot"
    assert "cpp" in (payload.note or "")
    assert {item["path"] for item in payload.files if item["language"] == "cpp"} == {
        "include/math.hpp",
        "src/legacy.c",
        "src/main.cpp",
        "src/math.cpp",
    }
    assert "demo.Calculator" in _ids(payload)
