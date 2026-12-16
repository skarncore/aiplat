from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from aiplat.storage import Database
from aiplat.tasks import TaskRepository


def _prepare(tmp_path: Path) -> Path:
    root = tmp_path / "memory-project"
    root.mkdir()
    db = Database(root / ".aiplat" / "state.db")
    try:
        TaskRepository(db).create_project("memory-project", str(root))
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
    payload = structured if structured else json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def test_memory_management_over_stdio(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        first = _data(
            await session.call_tool(
                "memory_add",
                {
                    "statement": "D-100: выбран SQLite",
                    "kind": "decision",
                    "confirmed": True,
                    "source_ref": "docs/DECISIONS.md#d-100",
                    "decision_id": "D-100",
                    "meta": {"area": "storage"},
                },
            )
        )
        duplicate = _data(
            await session.call_tool(
                "memory_add",
                {
                    "statement": "D-100: выбран SQLite",
                    "kind": "decision",
                    "confirmed": True,
                    "source_ref": "docs/DECISIONS.md#d-100",
                    "decision_id": "D-100",
                },
            )
        )
        replaced = _data(
            await session.call_tool(
                "memory_add",
                {
                    "statement": "D-100: выбран SQLite в WAL-режиме",
                    "kind": "decision",
                    "confirmed": True,
                    "source_ref": "docs/DECISIONS.md#d-100",
                    "decision_id": "D-100",
                },
            )
        )
        old = _data(
            await session.call_tool(
                "memory_get", {"knowledge_id": first["data"]["id"]}
            )
        )
        draft = _data(
            await session.call_tool(
                "memory_add",
                {
                    "statement": "D-100: черновик, не должен заменить",
                    "kind": "decision",
                    "confirmed": False,
                    "decision_id": "D-100",
                },
            )
        )
        listed = _data(
            await session.call_tool(
                "memory_list",
                {"kind": "decision", "decision_id": "D-100"},
            )
        )
        fact = _data(
            await session.call_tool(
                "memory_add",
                {"statement": "Факт для замены", "confirmed": False},
            )
        )
        superseded = _data(
            await session.call_tool(
                "memory_supersede",
                {
                    "knowledge_id": fact["data"]["id"],
                    "statement": "Факт заменён",
                    "reason": "уточнение",
                    "confirmed": True,
                    "source_ref": "session:test",
                },
            )
        )
        stale = _data(
            await session.call_tool(
                "memory_mark_stale",
                {
                    "knowledge_id": superseded["data"]["id"],
                    "reason": "передумали",
                },
            )
        )
        warned = _data(
            await session.call_tool(
                "memory_add",
                {"statement": "Подтверждено без источника", "confirmed": True},
            )
        )
        return (
            first,
            duplicate,
            replaced,
            old,
            draft,
            listed,
            fact,
            superseded,
            stale,
            warned,
        )

    first, duplicate, replaced, old, draft, listed, fact, superseded, stale, warned = _call(
        root, scenario
    )

    assert first["ok"] is True
    assert first["data"]["meta"]["decision_id"] == "D-100"
    assert first["data"]["meta"]["area"] == "storage"
    assert first["data"]["warnings"] == []

    assert duplicate["data"]["duplicate"] is True
    assert duplicate["data"]["id"] == first["data"]["id"]

    assert replaced["data"]["superseded"] == first["data"]["id"]
    assert replaced["data"]["meta"]["supersedes"] == first["data"]["id"]
    assert "WAL" in replaced["data"]["statement"]

    assert old["data"]["status"] == "stale"
    assert old["data"]["superseded_by"] == replaced["data"]["id"]
    assert old["data"]["meta"]["decision_id"] == "D-100"

    assert draft["data"]["duplicate"] is True
    assert draft["data"]["id"] == replaced["data"]["id"]
    assert "подтверждено" in draft["data"]["warnings"][-1]

    assert listed["data"]["count"] == 1
    assert listed["data"]["items"][0]["id"] == replaced["data"]["id"]

    assert superseded["data"]["superseded"] == fact["data"]["id"]
    assert superseded["data"]["status"] == "confirmed"
    assert superseded["data"]["meta"]["supersede_reason"] == "уточнение"

    assert stale["data"]["status"] == "stale"
    assert stale["data"]["meta"]["stale_reason"] == "передумали"
    assert stale["data"]["marked_stale"] is True

    assert warned["data"]["warnings"]
    assert "source_ref" in warned["data"]["warnings"][0]


def test_memory_search_morphology_and_synonym(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        await session.call_tool(
            "memory_add",
            {
                "statement": "Каталоги репозитория описаны в docs",
                "kind": "fact",
                "confirmed": True,
            },
        )
        result = _data(
            await session.call_tool("memory_search", {"query": "структура"})
        )
        payload = result.get("data", result)
        statements = [item["statement"] for item in payload.get("items", [])]
        assert "Каталоги репозитория описаны в docs" in statements

    _call(root, scenario)


def test_memory_argument_aliases(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        added = _data(
            await session.call_tool(
                "memory_add", {"title": "Факт из title", "confirmed": False}
            )
        )
        fetched = _data(
            await session.call_tool("memory_get", {"id": added["data"]["id"]})
        )
        replaced = _data(
            await session.call_tool(
                "memory_supersede",
                {"id": added["data"]["id"], "text": "Факт заменён"},
            )
        )
        staled = _data(
            await session.call_tool(
                "memory_mark_stale",
                {"id": replaced["data"]["id"], "reason": "тест"},
            )
        )
        return added, fetched, replaced, staled

    added, fetched, replaced, staled = _call(root, scenario)

    assert added["ok"] is True
    assert added["data"]["statement"] == "Факт из title"
    assert fetched["ok"] is True
    assert fetched["data"]["id"] == added["data"]["id"]
    assert fetched["data"]["statement"] == "Факт из title"
    assert replaced["ok"] is True
    assert replaced["data"]["statement"] == "Факт заменён"
    assert replaced["data"]["superseded"] == added["data"]["id"]
    assert staled["ok"] is True
    assert staled["data"]["marked_stale"] is True
