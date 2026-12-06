from __future__ import annotations

import shutil
from pathlib import Path

from aiplat.codeintel import CodeIndexRepository, KotlinAdapter, detect_language, detect_languages
from aiplat.codeintel.registry import build_adapter, count_sources, source_count_for
from aiplat.codeintel.multi import MultiAdapter

FIXTURES = Path(__file__).parent / "fixtures"


def _prepare(tmp_path, repo, fixture: str = "kotlin-mini"):
    root = tmp_path / fixture
    shutil.copytree(FIXTURES / fixture, root)
    project = repo.create_project(fixture, str(root))
    payload = KotlinAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)
    return root, project, payload


def _ids(payload):
    return {symbol.id for symbol in payload.symbols}


def test_detect_kotlin_project(tmp_path):
    root = tmp_path / "kotlin-mini"
    shutil.copytree(FIXTURES / "kotlin-mini", root)

    counts = count_sources(root)
    assert counts["kt"] == 7
    assert counts["java"] == 0
    assert detect_language(root) == "kotlin"
    assert detect_languages(root) == ["kotlin"]
    assert source_count_for({"kt": 7}, "kotlin") == 7
    assert build_adapter("kotlin").language == "kotlin"


def test_index_builds_kotlin_symbols(tmp_path, repo):
    _, project, payload = _prepare(tmp_path, repo)

    assert payload.language == "kotlin"
    assert payload.adapter == "kotlin-heuristic"
    assert payload.note and "эвристическ" in payload.note
    assert {item["path"] for item in payload.files} == {
        "build.gradle.kts",
        "src/main/kotlin/com/example/App.kt",
        "src/main/kotlin/com/example/Extra2.kt",
        "src/main/kotlin/com/example/Extra3.kt",
        "src/main/kotlin/com/example/Extra4.kt",
        "src/main/kotlin/com/example/Extra5.kt",
        "src/main/kotlin/com/example/Formatter.kt",
    }

    ids = _ids(payload)
    assert {
        "com.example.Greeter",
        "com.example.Greeter.greet",
        "com.example.User",
        "com.example.App",
        "com.example.App.greet",
        "com.example.App.Companion",
        "com.example.App.Companion.create",
        "com.example.Registry",
        "com.example.Registry.register",
        "com.example.greetTwice",
        "com.example.helper2",
        "com.example.util.Formatter",
        "com.example.util.Formatter.format",
    } <= ids

    by_id = {symbol.id: symbol for symbol in payload.symbols}
    assert by_id["com.example.Greeter"].kind == "interface"
    assert by_id["com.example.User"].kind == "class"
    assert by_id["com.example.Registry"].kind == "object"
    assert by_id["com.example.App.Companion.create"].kind == "method"
    assert by_id["com.example.App.Companion.create"].signature == "fun create(): App"
    assert by_id["com.example.greetTwice"].signature == (
        "fun App.greetTwice(name: String): String"
    )
    assert by_id["com.example.App"].start_line == 11
    assert by_id["com.example.App"].end_line >= 20
    assert "user" not in {symbol.name for symbol in payload.symbols}

    stored = CodeIndexRepository(repo.db).meta(project.id)
    assert stored is not None
    assert stored.language == "kotlin"


def test_kotlin_calls_and_relations(tmp_path, repo):
    _, _, payload = _prepare(tmp_path, repo)

    relations = {(item.kind, item.from_id, item.to_id) for item in payload.relations}
    assert ("extends", "com.example.App", "Greeter") in relations
    assert (
        "import",
        "file:src/main/kotlin/com/example/App.kt",
        "com.example.util.Formatter",
    ) in relations
    assert not any(item.to_id == "String" for item in payload.relations)

    calls = list(payload.calls)
    greet = [item for item in calls if item.caller_id == "com.example.App.greet"]
    assert any(
        item.callee_id == "com.example.User" and item.resolution == "exact"
        for item in greet
    )
    external = [item for item in greet if item.callee_hint]
    assert external and external[0].resolution == "unresolved"
    assert external[0].callee_hint == "com.example.App.formatter.format"

    twice = [item for item in calls if item.caller_id == "com.example.greetTwice"]
    assert len(twice) == 2
    assert all(item.callee_id == "com.example.App.greet" for item in twice)
    assert all(item.resolution == "exact" for item in twice)


def test_index_files_is_incremental(tmp_path):
    root = tmp_path / "kotlin-mini"
    shutil.copytree(FIXTURES / "kotlin-mini", root)
    adapter = KotlinAdapter()
    full = adapter.index(root)

    payload = adapter.index_files(
        root,
        ["src/main/kotlin/com/example/Formatter.kt"],
        context=full.symbols,
    )
    ids = _ids(payload)
    assert "com.example.util.Formatter" in ids
    assert "com.example.util.Formatter.format" in ids
    assert "com.example.App" not in ids
    assert {item["path"] for item in payload.files} == {
        "src/main/kotlin/com/example/Formatter.kt"
    }


def test_polyglot_merges_kotlin_and_python(tmp_path):
    root = tmp_path / "mixed"
    shutil.copytree(FIXTURES / "kotlin-mini", root)
    (root / "pyproject.toml").write_text("[project]\nname = 'mixed'\n")
    for index in range(5):
        (root / f"module{index}.py").write_text(
            f"def function{index}() -> int:\n    return {index}\n"
        )

    assert set(detect_languages(root)) == {"kotlin", "python"}
    payload = MultiAdapter().index(root)
    assert payload.language == "polyglot"
    assert "kotlin" in (payload.note or "")
    assert {item["path"] for item in payload.files if item["language"] == "kotlin"}
    assert "com.example.App" in {symbol.id for symbol in payload.symbols}
