from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

SOURCE = """\
def hello(name):
    return f"hi {name}"


class Greeter:
    def greet(self):
        return hello("x")
"""


def _write_project(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sample.py").write_text(SOURCE, encoding="utf-8")


def _payload(result) -> dict:
    structured = getattr(result, "structuredContent", None)
    payload = structured if structured else json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def _call(root: Path, action, *, auto: bool = True, db: Path | None = None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"AIPLAT_ROOT", "AIPLAT_DB", "AIPLAT_AUTO_INDEX"}
    }
    if auto:
        env["AIPLAT_AUTO_INDEX"] = "1"
    if db is not None:
        env["AIPLAT_DB"] = str(db)

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "aiplat.mcp_server"],
            cwd=str(root),
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=30)
                return await asyncio.wait_for(action(session), timeout=90)

    return asyncio.run(scenario())


def test_auto_index_current_directory(tmp_path):
    root = tmp_path / "project"
    _write_project(root)

    async def scenario(session):
        status = await session.call_tool("code_index_status", {})
        found = await session.call_tool("code_find_symbol", {"name": "Greeter"})
        return status, found

    status, found = _call(root, scenario)

    data = _payload(status)
    assert data["ok"] is True
    assert data["data"]["index"]["indexed"] is True
    assert data["data"]["index"]["files"] >= 1
    assert (root / ".aiplat" / "state.db").is_file()

    symbols = _payload(found)["data"]["symbols"]
    assert any(item["name"] == "Greeter" for item in symbols)


def test_auto_index_explicit_project_path(tmp_path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    other = tmp_path / "other"
    _write_project(other)

    async def scenario(session):
        return await session.call_tool(
            "code_index_status",
            {"project": str(other)},
        )

    data = _payload(_call(cwd, scenario))

    assert data["ok"] is True
    assert data["data"]["index"]["root"] == str(other)
    assert (other / ".aiplat" / "state.db").is_file()


def test_project_id_from_shared_db(tmp_path):
    first = tmp_path / "first"
    _write_project(first)
    second = tmp_path / "second"
    second.mkdir()
    shared = tmp_path / "shared.db"

    async def info(session):
        return await session.call_tool("code_project_info", {})

    project_id = _payload(_call(first, info, db=shared))["data"]["project_id"]

    async def status(session):
        return await session.call_tool(
            "code_index_status",
            {"project": project_id},
        )

    data = _payload(_call(second, status, db=shared))

    assert data["ok"] is True
    assert data["data"]["project_id"] == project_id
    assert data["data"]["index"]["root"] == str(first)
    assert not (second / ".aiplat" / "state.db").exists()


def test_auto_index_is_opt_in(tmp_path):
    root = tmp_path / "project"
    _write_project(root)

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    data = _payload(_call(root, scenario, auto=False))

    assert data["ok"] is False
    assert data["type"] == "FileNotFoundError"
    assert not (root / ".aiplat" / "state.db").exists()


def test_zero_file_index_is_reindexed(tmp_path):
    from aiplat.codeintel import reindex_project
    from aiplat.storage import Database
    from aiplat.tasks import TaskRepository

    root = tmp_path / "project"
    _write_project(root)

    db = Database(root / ".aiplat" / "state.db")
    project = TaskRepository(db).create_project(root.name, str(root))
    empty = reindex_project(db, project.id, root, language="java")
    assert empty["files"] == 0
    db.close()

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    data = _payload(_call(root, scenario))

    assert data["ok"] is True
    assert data["data"]["index"]["language"] == "python"
    assert data["data"]["index"]["files"] == 1


def test_docs_project_reports_docs_mode(tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "README.md").write_text("# Документ\n", encoding="utf-8")

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    data = _payload(_call(root, scenario))

    assert data["ok"] is True
    index = data["data"]["index"]
    assert index["mode"] == "docs"
    assert index["applicable"] is False
    assert index["files"] == 0
    assert data["data"]["coverage"] is None


def test_auto_index_kotlin_project(tmp_path):
    root = tmp_path / "kotlin"
    root.mkdir()
    (root / "Main.kt").write_text(
        "package demo\n\nclass Greeter {\n    fun greet(): String = \"hi\"\n}\n",
        encoding="utf-8",
    )

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    data = _payload(_call(root, scenario))

    assert data["ok"] is True
    index = data["data"]["index"]
    assert index["language"] == "kotlin"
    assert index["files"] == 1
    assert index["mode"] == "code"


def test_auto_index_cpp_project(tmp_path):
    root = tmp_path / "cpp"
    root.mkdir()
    (root / "main.cpp").write_text(
        "int helper() { return 1; }\nint main() { return helper(); }\n",
        encoding="utf-8",
    )

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    data = _payload(_call(root, scenario))

    assert data["ok"] is True
    index = data["data"]["index"]
    assert index["language"] == "cpp"
    assert index["files"] == 1
    assert index["mode"] == "code"


def test_auto_reindex_updates_stale_index(tmp_path, monkeypatch):
    root = tmp_path / "project"
    _write_project(root)

    async def status(session):
        return await session.call_tool("code_index_status", {})

    first = _payload(_call(root, status))
    assert first["data"]["index"]["stale"] is False

    (root / "sample.py").write_text(
        "def hello(name):\n    return f'hi {name}'\n\n\ndef added():\n    return 1\n",
        encoding="utf-8",
    )

    stale = _payload(_call(root, status))
    assert stale["data"]["index"]["stale"] is True

    monkeypatch.setenv("AIPLAT_AUTO_REINDEX", "1")
    fresh = _payload(_call(root, status))
    assert fresh["data"]["index"]["stale"] is False


def test_project_info_reports_coverage(tmp_path):
    root = tmp_path / "project"
    _write_project(root)

    async def info(session):
        return await session.call_tool("code_project_info", {})

    data = _payload(_call(root, info))

    assert data["ok"] is True
    assert data["data"]["coverage"] == 1.0
    assert data["data"]["resolution_rate"] == 1.0
    assert data["data"]["index"]["mode"] == "code"
