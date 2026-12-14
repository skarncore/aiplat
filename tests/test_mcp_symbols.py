from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from aiplat.codeintel import CodeIndexRepository, CodeIntel, PythonAdapter
from aiplat.memory import CONFIRMED, SqliteMemory
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

SOURCE = """\
def save(value):
    return value


def caller():
    return save(1)
"""


def _prepare(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "py-mini"
    (root / "src").mkdir(parents=True)
    (root / "src" / "demo.py").write_text(SOURCE, encoding="utf-8")

    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).create_project("py-mini", str(root))
        CodeIndexRepository(db).replace(project.id, PythonAdapter().index(root))
        found = CodeIntel(db).find_symbol(project.id, "save")
        assert found, "адаптер не нашёл save"
        return root, project.id, found[0]["id"]
    finally:
        db.close()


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
    payload = structured if structured else json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def test_symbol_context_combines_calls_and_knowledge(tmp_path):
    root, _, symbol_id = _prepare(tmp_path)

    async def scenario(session):
        names = {tool.name for tool in (await session.list_tools()).tools}
        confirmed = await session.call_tool(
            "memory_add",
            {
                "statement": "save проверяет входные данные",
                "confirmed": True,
                "symbol_id": symbol_id,
            },
        )
        hypothesis = await session.call_tool(
            "memory_add",
            {"statement": "возможно, save стоит кешировать", "symbol_id": symbol_id},
        )
        context = await session.call_tool(
            "code_symbol_context", {"symbol_id": symbol_id}
        )
        limited = await session.call_tool(
            "code_symbol_context",
            {"symbol_id": symbol_id, "knowledge_limit": 1},
        )
        alias = await session.call_tool(
            "code_symbol_context", {"symbol": "save"}
        )
        by_name = await session.call_tool(
            "code_symbol_context", {"name": "save"}
        )
        search = await session.call_tool(
            "memory_search", {"symbol_id": symbol_id}
        )
        return names, confirmed, hypothesis, context, limited, alias, by_name, search

    names, confirmed, hypothesis, context, limited, alias, by_name, search = _call(
        root, scenario
    )

    assert "code_symbol_context" in names
    assert _data(confirmed)["data"]["symbol_ids"] == [symbol_id]
    assert _data(hypothesis)["data"]["symbol_ids"] == [symbol_id]

    payload = _data(context)["data"]
    assert payload["symbol_found"] is True
    assert payload["symbol"]["id"] == symbol_id
    assert payload["knowledge_count"] == 2
    assert payload["knowledge_returned"] == 2
    assert {item["status"] for item in payload["knowledge"]} == {
        CONFIRMED,
        "hypothesis",
    }
    assert any(item["caller"].endswith("caller") for item in payload["callers"])
    assert payload["index"]["stale"] is False
    limited_payload = _data(limited)["data"]
    assert limited_payload["knowledge_count"] == 2
    assert limited_payload["knowledge_returned"] == 1

    for alias_result in (alias, by_name):
        alias_payload = _data(alias_result)["data"]
        assert alias_payload["symbol_found"] is True
        assert alias_payload["symbol"]["id"] == symbol_id
        assert alias_payload["knowledge_count"] == 2

    search_payload = _data(search)["data"]
    assert search_payload["count"] == 2
    assert search_payload["symbol_id"] == symbol_id
    assert search_payload["symbol_found"] is True


def test_memory_add_rejects_unknown_symbol(tmp_path):
    root, _, _ = _prepare(tmp_path)

    async def scenario(session):
        return await session.call_tool(
            "memory_add",
            {"statement": "ошибка", "symbol_id": "pkg.missing"},
        )

    result = _data(_call(root, scenario))
    assert result["ok"] is False
    assert result["type"] == "KeyError"


def test_context_keeps_linked_knowledge_when_symbol_disappeared(tmp_path):
    root, project_id, symbol_id = _prepare(tmp_path)
    db = Database(root / ".aiplat" / "state.db")
    try:
        SqliteMemory(db).add(project_id, "историческое знание", symbol_id=symbol_id)
        with db.transaction() as cur:
            cur.execute(
                "DELETE FROM code_symbols WHERE project_id = ? AND symbol_id = ?",
                (project_id, symbol_id),
            )
    finally:
        db.close()

    async def scenario(session):
        return await session.call_tool(
            "code_symbol_context", {"symbol_id": symbol_id}
        )

    payload = _data(_call(root, scenario))["data"]
    assert payload["symbol_found"] is False
    assert payload["symbol"] is None
    assert payload["callers"] == []
    assert payload["callees"] == []
    assert payload["knowledge_count"] == 1
    assert payload["stale_knowledge_count"] == 0
    assert payload["knowledge"][0]["symbol_ids"] == [symbol_id]


def test_stale_linked_knowledge_is_available_on_request(tmp_path):
    root, project_id, symbol_id = _prepare(tmp_path)
    db = Database(root / ".aiplat" / "state.db")
    try:
        memory = SqliteMemory(db)
        saved = memory.add(project_id, "старое правило", symbol_id=symbol_id)
        memory.mark_stale(project_id, saved.id)
        with db.transaction() as cur:
            cur.execute(
                "DELETE FROM code_symbols WHERE project_id = ? AND symbol_id = ?",
                (project_id, symbol_id),
            )
    finally:
        db.close()

    async def scenario(session):
        context = await session.call_tool(
            "code_symbol_context", {"symbol_id": symbol_id}
        )
        search = await session.call_tool(
            "memory_search",
            {"symbol_id": symbol_id, "include_stale": True},
        )
        return context, search

    context_result, search_result = _call(root, scenario)
    payload = _data(context_result)["data"]
    assert payload["symbol_found"] is False
    assert payload["knowledge_count"] == 0
    assert payload["stale_knowledge_count"] == 1
    assert payload["knowledge"] == []

    search_payload = _data(search_result)["data"]
    assert search_payload["count"] == 1
    assert search_payload["items"][0]["status"] == "stale"


def test_code_reindex_initializes_missing_state(tmp_path):
    root = tmp_path / "fresh"
    (root / "src").mkdir(parents=True)
    (root / "src" / "demo.py").write_text(SOURCE, encoding="utf-8")

    async def scenario(session):
        before = await session.call_tool("code_project_info", {})
        task_before = await session.call_tool(
            "task_create", {"goal": "нельзя", "steps": [{"id": "a"}]}
        )
        reindexed = await session.call_tool(
            "code_reindex", {"language": "python"}
        )
        found = await session.call_tool("code_find_symbol", {"name": "save"})
        return before, task_before, reindexed, found

    before, task_before, reindexed, found = _call(root, scenario)

    assert _data(before)["ok"] is False
    assert _data(before)["type"] == "FileNotFoundError"
    assert _data(task_before)["ok"] is False
    assert _data(task_before)["type"] == "FileNotFoundError"

    payload = _data(reindexed)
    assert payload["ok"] is True
    assert payload["data"]["language"] == "python"
    assert payload["data"]["files"] == 1
    assert payload["data"]["symbols"] == 3
    assert _data(found)["data"]["count"] == 1
    assert (root / ".aiplat" / "state.db").is_file()


def test_symbol_context_requires_reference(tmp_path):
    root, _, _ = _prepare(tmp_path)

    async def scenario(session):
        empty = await session.call_tool("code_symbol_context", {})
        missing = await session.call_tool(
            "code_symbol_context", {"symbol": "no_such_symbol"}
        )
        return empty, missing

    empty, missing = _call(root, scenario)

    payload = _data(empty)
    assert payload["ok"] is False
    assert payload["type"] == "ValueError"

    unknown = _data(missing)["data"]
    assert unknown["symbol_found"] is False
    assert unknown["match"] == "not_found"
    assert unknown["candidates"] == []


def test_symbol_context_accepts_file_path(tmp_path):
    root, _, _ = _prepare(tmp_path)

    async def scenario(session):
        result = await session.call_tool(
            "code_symbol_context", {"symbol": "src/demo.py"}
        )
        return result

    payload = _data(_call(root, scenario))["data"]

    assert payload["match"] == "file"
    assert payload["file"] == "src/demo.py"
    assert payload["symbol_found"] is False
    assert payload["candidates_total"] >= 2
    assert "save" in {item["name"] for item in payload["candidates"]}
    assert "hint" in payload
