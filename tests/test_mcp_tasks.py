from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from aiplat.storage import Database
from aiplat.tasks import TaskRepository


def _prepare(tmp_path: Path) -> Path:
    root = tmp_path / "task-project"
    root.mkdir()
    db = Database(root / ".aiplat" / "state.db")
    try:
        TaskRepository(db).create_project("task-project", str(root))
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


def test_task_lifecycle_over_stdio(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = await session.call_tool(
            "task_create",
            {
                "goal": "Спланировать и применить",
                "steps": [
                    {"id": "plan", "title": "План", "kind": "thought"},
                    {
                        "id": "apply",
                        "title": "Применение",
                        "kind": "edit",
                        "depends_on": ["plan"],
                    },
                ],
            },
        )
        created_data = _data(created)
        task_id = created_data["data"]["task"]["id"]
        started = await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "plan", "action": "start"},
        )
        doubled = await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "plan", "action": "start"},
        )
        completed = await session.call_tool(
            "task_step",
            {
                "task_id": task_id,
                "step_id": "plan",
                "action": "complete",
                "output": {"plan": ["шаг 1", "шаг 2"]},
            },
        )
        premature = await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "apply", "action": "complete"},
        )
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "apply", "action": "start"},
        )
        finished = await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "apply", "action": "complete"},
        )
        status = await session.call_tool("task_status", {"task_id": task_id})
        return created_data, started, doubled, completed, premature, finished, status

    created, started, doubled, completed, premature, finished, status = _call(root, scenario)
    status = _data(status)["data"]

    assert created["ok"] is True
    assert created["data"]["task"]["status"] == "pending"
    assert len(created["data"]["ready"]) == 1
    task_id = created["data"]["task"]["id"]

    assert _data(started)["ok"] is True
    assert _data(started)["data"]["steps"][0]["status"] == "running"
    assert _data(started)["data"]["steps"][0]["attempts"] == 1

    assert _data(doubled)["ok"] is False
    assert _data(doubled)["type"] == "RuntimeError"

    completed_data = _data(completed)["data"]
    assert completed_data["task"]["status"] == "running"
    assert [step["id"] for step in completed_data["steps"] if step["ready"]] == [f"{task_id}:apply"]
    assert completed_data["steps"][0]["output"] == {"plan": ["шаг 1", "шаг 2"]}

    assert _data(premature)["ok"] is False
    assert _data(premature)["type"] == "RuntimeError"

    assert _data(finished)["data"]["task"]["status"] == "done"
    assert status["task"]["status"] == "done"
    assert status["counts"] == {"done": 2}
    assert status["checkpoint"] is not None
    assert "task_done" in {event["type"] for event in status["recent_events"]}


def test_task_recover_and_cancel_over_stdio(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = _data(
            await session.call_tool(
                "task_create",
                {"goal": "Пережить падение", "steps": [{"id": "work", "title": "Работа"}]},
            )
        )
        task_id = created["data"]["task"]["id"]
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "work", "action": "start"},
        )
        recovered = _data(await session.call_tool("task_recover", {"task_id": task_id}))
        cancelled = _data(await session.call_tool("task_cancel", {"task_id": task_id}))
        latest = _data(await session.call_tool("task_status", {}))
        return task_id, recovered, cancelled, latest

    task_id, recovered, cancelled, latest = _call(root, scenario)

    assert recovered["ok"] is True
    step = recovered["data"]["steps"][0]
    assert step["status"] == "pending"
    assert step["attempts"] == 1
    assert "task_recovered" in {event["type"] for event in recovered["data"]["recent_events"]}

    assert cancelled["data"]["task"]["status"] == "cancelled"
    assert cancelled["data"]["steps"][0]["status"] == "blocked"
    assert latest["data"]["task"]["id"] == task_id


def test_task_validation_and_isolation(tmp_path):
    root = _prepare(tmp_path)
    other = tmp_path / "other"
    other.mkdir()

    async def scenario(session):
        empty = await session.call_tool("task_create", {"goal": " ", "steps": []})
        cycle = await session.call_tool(
            "task_create",
            {
                "goal": "цикл",
                "steps": [
                    {"id": "a", "depends_on": ["b"]},
                    {"id": "b", "depends_on": ["a"]},
                ],
            },
        )
        bad_attempts = await session.call_tool(
            "task_create",
            {"goal": "плохой шаг", "steps": [{"id": "x", "max_attempts": 0}]},
        )
        bad_input = await session.call_tool(
            "task_create",
            {"goal": "плохой input", "steps": [{"id": "x", "input": "not-an-object"}]},
        )
        foreign = await session.call_tool("task_status", {"project": str(other)})
        unknown = await session.call_tool(
            "task_step",
            {"task_id": "task_missing", "step_id": "x", "action": "explode"},
        )
        return empty, cycle, bad_attempts, bad_input, foreign, unknown

    empty, cycle, bad_attempts, bad_input, foreign, unknown = _call(root, scenario)

    assert _data(empty)["ok"] is False
    assert _data(empty)["type"] == "ValueError"
    assert _data(cycle)["ok"] is False
    assert "цикл" in _data(cycle)["error"]
    assert _data(bad_attempts)["ok"] is False
    assert _data(bad_attempts)["type"] == "ValueError"
    assert _data(bad_input)["ok"] is False
    assert _data(bad_input)["type"] == "ValueError"
    assert _data(foreign)["ok"] is False
    assert _data(foreign)["type"] == "PermissionError"
    assert _data(unknown)["ok"] is False
    assert _data(unknown)["type"] == "KeyError"


def test_task_complete_and_result_over_stdio(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = _data(
            await session.call_tool(
                "task_create",
                {
                    "goal": "Проверить результат",
                    "acceptance": "Результат записан",
                    "steps": [{"id": "work", "title": "Работа"}],
                },
            )
        )
        task_id = created["data"]["task"]["id"]
        premature = _data(
            await session.call_tool(
                "task_complete",
                {"task_id": task_id, "summary": "рано"},
            )
        )
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "work", "action": "start"},
        )
        await session.call_tool(
            "task_step",
            {
                "task_id": task_id,
                "step_id": "work",
                "action": "complete",
                "output": {"files": 3},
            },
        )
        before = _data(await session.call_tool("task_status", {"task_id": task_id}))
        completed = _data(
            await session.call_tool(
                "task_complete",
                {
                    "task_id": task_id,
                    "summary": "Работа выполнена",
                    "result": {"files": 3},
                    "acceptance_met": True,
                    "acceptance_note": "проверено",
                },
            )
        )
        result = _data(
            await session.call_tool(
                "task_result",
                {"task_id": task_id, "history": True},
            )
        )
        after = _data(await session.call_tool("task_status", {"task_id": task_id}))
        return task_id, premature, before, completed, result, after

    task_id, premature, before, completed, result, after = _call(root, scenario)

    assert premature["ok"] is False
    assert premature["type"] == "RuntimeError"
    assert before["data"]["task"]["status"] == "done"
    assert before["data"]["result_missing"] is True
    assert before["data"]["result"] is None

    assert completed["ok"] is True
    assert completed["data"]["task"]["status"] == "done"
    assert completed["data"]["result"]["summary"] == "Работа выполнена"
    assert completed["data"]["result_missing"] is False
    assert completed["data"]["acceptance_pending"] is False

    assert result["data"]["result"]["result"] == {"files": 3}
    assert result["data"]["total"] == 1
    assert len(result["data"]["history"]) == 1

    assert after["data"]["result"]["summary"] == "Работа выполнена"
    assert after["data"]["results_total"] == 1
    assert "task_result_recorded" in {
        event["type"] for event in after["data"]["recent_events"]
    }


def test_unknown_task_id_hints_project(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        return _data(
            await session.call_tool(
                "task_status", {"task_id": "task_deadbeef0000"}
            )
        )

    data = _call(root, scenario)
    assert data["ok"] is False
    assert data["type"] == "KeyError"
    assert "project" in data["error"]


def test_task_get_and_list_with_title_alias(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = _data(
            await session.call_tool(
                "task_create",
                {
                    "title": "Проверить алиасы",
                    "steps": [{"id": "one", "title": "Шаг"}],
                },
            )
        )
        task_id = created["data"]["task"]["id"]
        fetched = _data(
            await session.call_tool("task_get", {"task_id": task_id})
        )
        listed = _data(await session.call_tool("task_list", {}))
        pending = _data(
            await session.call_tool("task_list", {"status": "pending"})
        )
        done = _data(await session.call_tool("task_list", {"status": "done"}))
        return created, fetched, listed, pending, done

    created, fetched, listed, pending, done = _call(root, scenario)

    assert created["ok"] is True
    assert created["data"]["task"]["goal"] == "Проверить алиасы"
    task_id = created["data"]["task"]["id"]

    assert fetched["ok"] is True
    assert fetched["data"]["task"]["id"] == task_id

    assert listed["ok"] is True
    assert listed["data"]["total"] == 1
    assert listed["data"]["tasks"][0]["id"] == task_id
    assert pending["data"]["total"] == 1
    assert done["data"]["total"] == 0


def test_task_complete_accepts_string_result(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = _data(
            await session.call_tool(
                "task_create",
                {"goal": "Строковый результат", "steps": [{"id": "one"}]},
            )
        )
        task_id = created["data"]["task"]["id"]
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "one", "action": "start"},
        )
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "one", "action": "complete"},
        )
        return _data(
            await session.call_tool(
                "task_complete",
                {"task_id": task_id, "summary": "Готово", "result": "строкой"},
            )
        )

    completed = _call(root, scenario)

    assert completed["ok"] is True
    assert completed["data"]["task"]["status"] == "done"
    assert completed["data"]["result"]["result"] == {"value": "строкой"}


def test_task_step_accepts_string_output(tmp_path):
    root = _prepare(tmp_path)

    async def scenario(session):
        created = _data(
            await session.call_tool(
                "task_create",
                {"goal": "Строковый output", "steps": [{"id": "one"}]},
            )
        )
        task_id = created["data"]["task"]["id"]
        await session.call_tool(
            "task_step",
            {"task_id": task_id, "step_id": "one", "action": "start"},
        )
        return _data(
            await session.call_tool(
                "task_step",
                {
                    "task_id": task_id,
                    "step_id": "one",
                    "action": "complete",
                    "output": "готово",
                },
            )
        )

    completed = _call(root, scenario)

    assert completed["ok"] is True
    step = completed["data"]["steps"][0]
    assert step["status"] == "done"
    assert step["output"] == {"value": "готово"}
