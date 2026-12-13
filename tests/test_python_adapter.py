from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from aiplat.codeintel import CodeIndexRepository, CodeIntel, PythonAdapter, detect_language
from aiplat.mcp_server import _internal_resolution_rate
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

FIXTURES = Path(__file__).parent / "fixtures"

SERVICE_CREATE = "pkg.service.Service.create"
REPO_SAVE = "pkg.repo.save"
HELPER_NORMALIZE = "pkg.helpers.normalize"


def _prepare(tmp_path, repo, fixture: str = "python-mini"):
    root = tmp_path / fixture
    shutil.copytree(FIXTURES / fixture, root)
    project = repo.create_project(fixture, str(root))
    payload = PythonAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)
    return root, project, payload


def test_index_builds_symbols_modules_and_calls(tmp_path, repo):
    _, project, payload = _prepare(tmp_path, repo)

    assert payload.language == "python"
    assert payload.adapter == "ast"
    assert {item["path"] for item in payload.files} == {
        "main.py",
        "pkg/__init__.py",
        "pkg/helpers.py",
        "pkg/repo.py",
        "pkg/service.py",
    }
    assert {item["module"] for item in payload.files} == {"root", "pkg"}
    assert {"pkg.service.Service", SERVICE_CREATE, REPO_SAVE} <= {
        symbol.id for symbol in payload.symbols
    }

    intel = CodeIntel(repo.db)
    found = intel.find_symbol(project.id, "Service")
    classes = [item["id"] for item in found if item["kind"] == "class"]
    assert classes == ["pkg.service.Service"]


def test_static_calls_are_resolved(tmp_path, repo):
    _, project, _ = _prepare(tmp_path, repo)
    intel = CodeIntel(repo.db)

    callees = intel.callees(project.id, SERVICE_CREATE)
    by_target = {item["callee"]: item for item in callees}
    assert by_target[REPO_SAVE]["resolution"] == "exact"
    assert by_target[REPO_SAVE]["dispatch"] == "direct"

    callers = intel.callers(project.id, REPO_SAVE)
    assert {item["caller"] for item in callers} == {SERVICE_CREATE}

    # self.method(...) — статически доказуемый вызов метода того же класса
    self_callers = intel.callers(project.id, SERVICE_CREATE)
    assert {item["caller"] for item in self_callers} >= {
        "pkg.service.Service.create_via_self"
    }


def test_constructor_and_import_chain(tmp_path, repo):
    _, project, _ = _prepare(tmp_path, repo)
    intel = CodeIntel(repo.db)

    # Service().create(...) в main.run
    callees = intel.callees(project.id, "main.run")
    targets = {item["callee"]: item for item in callees}
    assert SERVICE_CREATE in targets
    assert targets[SERVICE_CREATE]["dispatch"] == "virtual"

    # normalize импортирована из pkg.helpers
    repo_callees = intel.callees(project.id, REPO_SAVE)
    assert {item["callee"] for item in repo_callees} == {HELPER_NORMALIZE}

    # вызов run() на уровне модуля приписан модулю main
    module_calls = intel.callees(project.id, "main")
    assert [(item["callee"], item["caller"]) for item in module_calls] == [
        ("main.run", "main")
    ]


def test_trace_and_definition(tmp_path, repo):
    root, project, _ = _prepare(tmp_path, repo)
    intel = CodeIntel(repo.db)

    trace = intel.trace(project.id, "main.run", depth=4)
    ids = {node["id"] for node in trace["nodes"]}
    assert {"main.run", SERVICE_CREATE, REPO_SAVE, HELPER_NORMALIZE} <= ids

    symbol = intel.definition(project.id, "pkg/service.py", 9)
    assert symbol is not None
    assert symbol["id"] == SERVICE_CREATE

    # модуль накрывает весь файл, поэтому на строке 1 определяется он, а не метод
    module = intel.definition(project.id, "pkg/service.py", 1)
    assert module is not None and module["id"] == "pkg.service"


def test_unresolved_calls_stay_honest(tmp_path, repo):
    _, project, payload = _prepare(tmp_path, repo)

    # os/json/Path и прочие внешние вызовы не выдумываются
    assert any(call.resolution in ("unresolved", "external") for call in payload.calls)
    unresolved = [
        call for call in payload.calls if call.resolution in ("unresolved", "external")
    ]
    assert all(call.callee_id is None for call in unresolved)
    assert all(call.callee_hint for call in unresolved)

    intel = CodeIntel(repo.db)
    # builtin print не существует как символ проекта
    assert intel.callers(project.id, "print") == []


def test_external_calls_are_classified(tmp_path, repo):
    root = tmp_path / "pkg-ext"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "local.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    (root / "pkg" / "app.py").write_text(
        "import os\n"
        "from uuid import uuid4\n"
        "from pkg.local import helper\n\n\n"
        "def run(obj):\n"
        "    helper()\n"
        "    obj.helper()\n"
        "    uuid4()\n"
        "    os.getenv('X')\n"
        "    print('x')\n"
        "    return 1\n",
        encoding="utf-8",
    )
    project = repo.create_project("pkg-ext", str(root))
    payload = PythonAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)

    by_hint = {
        call.callee_hint: call.resolution
        for call in payload.calls
        if call.callee_hint is not None
    }
    assert by_hint["uuid4"] == "external"
    assert by_hint["os.getenv"] == "external"
    assert by_hint["print"] == "external"
    assert by_hint["obj.helper"] == "unresolved"
    assert any(call.resolution == "exact" for call in payload.calls)

    intel = CodeIntel(repo.db)
    references = intel.unresolved_references(project.id, "pkg.local.helper")
    assert references["count"] >= 1
    assert any(item["hint"] == "obj.helper" for item in references["samples"])

    status = intel.status(project.id)
    assert status["external_calls"] == 3
    assert _internal_resolution_rate(status) == 0.5


def test_broken_file_does_not_break_index(tmp_path, repo):
    root = tmp_path / "python-broken"
    shutil.copytree(FIXTURES / "python-broken", root)
    project = repo.create_project("python-broken", str(root))

    payload = PythonAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)

    assert {item["path"] for item in payload.files} == {"good.py", "bad.py"}
    assert [item["file"] for item in payload.diagnostics] == ["bad.py"]
    assert payload.diagnostics[0]["severity"] == "error"
    assert "good.ok" in {symbol.id for symbol in payload.symbols}
    # файл с ошибкой остаётся в индексе файлов, но без символов
    assert "bad" not in {symbol.id for symbol in payload.symbols}

    meta = CodeIndexRepository(repo.db).meta(project.id)
    assert meta is not None
    assert meta.extra["diagnostics"] == 1
    assert meta.extra["diagnostics_detail"][0]["file"] == "bad.py"
    status = CodeIntel(repo.db).status(project.id)
    assert status["diagnostics"] == 1
    assert status["diagnostics_detail"][0]["file"] == "bad.py"


def test_stale_detection_uses_python_suffixes(tmp_path, repo):
    root, project, _ = _prepare(tmp_path, repo)
    intel = CodeIntel(repo.db)

    assert intel.check_stale(project.id)["stale"] is False

    healthy = root / "pkg" / "new_mod.py"
    healthy.write_text("def added():\n    return 1\n", encoding="utf-8")
    for folder in (".venv", "venv"):
        hidden = root / folder / "lib" / "ignored.py"
        hidden.parent.mkdir(parents=True)
        hidden.write_text("def ignored():\n    return 1\n", encoding="utf-8")

    changes = intel.check_stale(project.id)
    assert changes["added"] == ["pkg/new_mod.py"]
    assert intel.status(project.id)["stale"] is True


def test_language_detection(tmp_path):
    python_root = tmp_path / "py"
    shutil.copytree(FIXTURES / "python-mini", python_root)
    assert detect_language(python_root) == "python"

    java_root = tmp_path / "java"
    shutil.copytree(FIXTURES / "java-mini", java_root)
    assert detect_language(java_root) == "java"

    marker_root = tmp_path / "marker"
    marker_root.mkdir()
    (marker_root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (marker_root / "Legacy.java").write_text("class Legacy {}\n", encoding="utf-8")
    assert detect_language(marker_root) == "python"


def test_src_layout_and_relative_imports(tmp_path):
    root = tmp_path / "srcproj"
    package = root / "src" / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")

    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "util.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    (package / "main.py").write_text(
        "from . import util\nfrom .util import helper\n\n\ndef run():\n"
        "    return util.helper() + helper()\n",
        encoding="utf-8",
    )
    # при наличии src/ тесты не попадают в индекс
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text("def test_run():\n    pass\n", encoding="utf-8")

    payload = PythonAdapter().index(root)

    assert {item["path"] for item in payload.files} == {
        "src/app/__init__.py",
        "src/app/main.py",
        "src/app/util.py",
    }
    assert "app.main.run" in {symbol.id for symbol in payload.symbols}
    calls = [call for call in payload.calls if call.caller_id == "app.main.run"]
    assert [call.callee_id for call in calls] == ["app.util.helper", "app.util.helper"]
    assert {call.resolution for call in calls} == {"exact"}


def test_cli_index_autodetects_language(tmp_path, capsys):
    from aiplat.cli import main

    root = tmp_path / "cli-python"
    shutil.copytree(FIXTURES / "python-mini", root)

    assert main(["--root", str(root), "index"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["language"] == "python"
    assert payload["files"] == 5

    # повторный запуск использует уже выбранный язык, а не переопределяет
    assert main(["--root", str(root), "index"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["language"] == "python"

    assert main(["--root", str(root), "find", "create"]) == 0
    found = json.loads(capsys.readouterr().out)
    ids = {item["id"] for item in found}
    assert SERVICE_CREATE in ids
    assert "pkg.service.Service.create_via_self" in ids


def _mcp(root: Path, action):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "aiplat.mcp_server"],
            env={**os.environ, "AIPLAT_ROOT": str(root)},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=30)
                return await asyncio.wait_for(action(session), timeout=90)

    return asyncio.run(scenario())


def _mcp_data(result):
    structured = getattr(result, "structuredContent", None)
    payload = structured if structured else json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def test_mcp_reindex_with_language_python(tmp_path):
    pytest.importorskip("mcp")
    root = tmp_path / "mcp-python"
    shutil.copytree(FIXTURES / "python-mini", root)
    db = Database(root / ".aiplat" / "state.db")
    try:
        TaskRepository(db).create_project("mcp-python", str(root))
    finally:
        db.close()

    async def scenario(session):
        reindexed = await session.call_tool("code_reindex", {"language": "python"})

        target = root / "pkg" / "repo.py"
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "return cleaned", "return cleaned.upper()"
            ),
            encoding="utf-8",
        )
        again = await session.call_tool("code_reindex", {})
        found = await session.call_tool("code_find_symbol", {"name": "Service"})
        callers = await session.call_tool("code_callers", {"symbol_id": REPO_SAVE})
        status = await session.call_tool("code_index_status", {})
        return reindexed, again, found, callers, status

    reindexed, again, found, callers, status = _mcp(root, scenario)

    payload = _mcp_data(reindexed)
    assert payload["ok"] is True
    assert payload["data"]["language"] == "python"
    assert payload["data"]["files"] == 5
    assert payload["data"]["mode"] == "full"

    incremental = _mcp_data(again)
    assert incremental["ok"] is True
    assert incremental["data"]["mode"] == "incremental"
    assert incremental["data"]["files_reindexed"] == 1
    assert incremental["data"]["files"] == 5

    symbols = _mcp_data(found)["data"]["symbols"]
    assert "pkg.service.Service" in {item["id"] for item in symbols}

    caller_data = _mcp_data(callers)["data"]["callers"]
    assert [item["caller"] for item in caller_data] == [SERVICE_CREATE]

    status_data = _mcp_data(status)["data"]
    assert status_data["index"]["language"] == "python"
    assert status_data["changes"]["stale"] is False


def test_mcp_reindex_accepts_source_roots_and_keeps_them(tmp_path):
    pytest.importorskip("mcp")
    root = tmp_path / "mcp-roots"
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

    async def scenario(session):
        first = await session.call_tool(
            "code_reindex",
            {
                "language": "python",
                "source_roots": os.pathsep.join(["src", "tests"]),
            },
        )
        found = await session.call_tool("code_find_symbol", {"name": "test_run"})
        (root / "src" / "app" / "extra.py").write_text(
            "VALUE = 1\n", encoding="utf-8"
        )
        second = await session.call_tool("code_reindex", {})
        found_after = await session.call_tool(
            "code_find_symbol", {"name": "test_run"}
        )
        return first, found, second, found_after

    first, found, second, found_after = _mcp(root, scenario)

    initial = _mcp_data(first)
    assert initial["ok"] is True
    assert initial["data"]["mode"] == "full"
    assert initial["data"]["files"] == 3
    assert _mcp_data(found)["data"]["count"] == 1

    after = _mcp_data(second)
    assert after["ok"] is True
    assert after["data"]["mode"] == "full"
    assert after["data"]["files"] == 4
    assert _mcp_data(found_after)["data"]["count"] == 1


def test_index_records_class_extends_relations(tmp_path):
    root = tmp_path / "py-extends"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "base.py").write_text(
        "class Base:\n    pass\n", encoding="utf-8"
    )
    (root / "pkg" / "models.py").write_text(
        "from pkg.base import Base\n"
        "from external.lib import Unknown\n\n"
        "class Middle(Base):\n"
        "    pass\n\n"
        "class WithExternal(Unknown):\n"
        "    pass\n",
        encoding="utf-8",
    )

    payload = PythonAdapter().index(root)

    relations = {
        (item.from_id, item.to_id, item.kind) for item in payload.relations
    }
    assert ("pkg.models.Middle", "pkg.base.Base", "extends") in relations
    assert not any(
        source == "pkg.models.WithExternal" and kind == "extends"
        for source, _target, kind in relations
    )
