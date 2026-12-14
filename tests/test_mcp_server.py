from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from aiplat.codeintel import CodeIndexRepository, JavaAdapter
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

FIXTURE = Path(__file__).parent / "fixtures" / "java-mini"

pytestmark = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")),
    reason="нужен JDK (java и javac)",
)

CREATE_USER = "com.example.UserService#createUser(java.lang.String)"


def _prepare(tmp_path: Path) -> Path:
    root = tmp_path / "java-mini"
    shutil.copytree(FIXTURE, root)
    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).create_project("java-mini", str(root))
        payload = JavaAdapter(cache_dir=tmp_path / "cache").index(root)
        CodeIndexRepository(db).replace(project.id, payload)
    finally:
        db.close()
    return root


def _call(root: Path, action):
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


def _data(result) -> dict:
    structured = getattr(result, "structuredContent", None)
    if structured:
        payload = structured
    else:
        payload = json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def test_server_exposes_code_tools(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        return await session.list_tools()

    tools = _call(root, scenario).tools
    names = {tool.name for tool in tools}

    assert {
        "code_project_info",
        "code_find_symbol",
        "code_definition",
        "code_callers",
        "code_callees",
        "code_trace",
        "code_dependencies",
        "code_symbol_context",
        "code_index_status",
        "code_reindex",
        "task_create",
        "task_status",
        "task_get",
        "task_list",
        "task_step",
        "task_recover",
        "task_cancel",
        "task_complete",
        "task_result",
        "memory_search",
        "memory_add",
        "memory_get",
        "memory_list",
        "memory_supersede",
        "memory_mark_stale",
    } <= names


def test_find_symbol_and_callers_over_stdio(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        found = await session.call_tool("code_find_symbol", {"name": "createUser"})
        found_by_query = await session.call_tool(
            "code_find_symbol", {"query": "createUser"}
        )
        callers = await session.call_tool(
            "code_callers",
            {"symbol_id": "com.example.Repository#save(java.lang.Object)"},
        )
        status = await session.call_tool("code_index_status", {})
        return found, found_by_query, callers, status

    found_result, query_result, callers_result, status_result = _call(root, scenario)

    found = _data(found_result)
    assert found["ok"] is True
    assert [item["id"] for item in found["data"]["symbols"]] == [CREATE_USER]
    assert found["data"]["items"] == found["data"]["symbols"]

    by_query = _data(query_result)
    assert by_query["ok"] is True
    assert [item["id"] for item in by_query["data"]["symbols"]] == [CREATE_USER]

    callers = _data(callers_result)
    assert callers["ok"] is True
    assert [item["caller"] for item in callers["data"]["callers"]] == [CREATE_USER]

    status = _data(status_result)
    assert status["ok"] is True
    assert status["data"]["index"]["indexed"] is True
    assert status["data"]["changes"]["stale"] is False


def test_status_reports_checked_stale_flag(tmp_path):
    root = _prepare(tmp_path)
    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).get_project_by_root(str(root))
        assert project is not None
        with db.transaction() as cur:
            cur.execute(
                "UPDATE index_meta SET stale = 1 WHERE project_id = ?",
                (project.id,),
            )
    finally:
        db.close()

    async def scenario(session):
        return await session.call_tool("code_index_status", {})

    payload = _data(_call(root, scenario))

    # Свежий сервер сам сверяется с диском и не отдаёт противоречия.
    assert payload["data"]["index"]["stale"] is False
    assert payload["data"]["changes"]["stale"] is False


def test_pinned_server_rejects_other_project(tmp_path):
    root = _prepare(tmp_path)
    other = tmp_path / "other"
    other.mkdir()

    async def scenario(session):
        return await session.call_tool("code_find_symbol", {"name": "User", "project": str(other)})

    payload = _data(_call(root, scenario))

    assert payload["ok"] is False
    assert payload["type"] == "PermissionError"


def test_memory_tools_keep_agent_knowledge_as_hypothesis(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        saved = await session.call_tool(
            "memory_add",
            {"statement": "Вызовы идут через интерфейс Repository", "kind": "architecture"},
        )
        search = await session.call_tool("memory_search", {"query": "Repository"})
        return saved, search

    saved_result, search_result = _call(root, scenario)

    saved = _data(saved_result)
    assert saved["ok"] is True
    assert saved["data"]["status"] == "hypothesis"

    search = _data(search_result)
    assert search["ok"] is True
    assert search["data"]["items"][0]["id"] == saved["data"]["id"]
