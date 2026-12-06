from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "java-modules"

pytestmark = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")),
    reason="нужен JDK (java и javac)",
)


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
                return await asyncio.wait_for(action(session), timeout=120)

    return asyncio.run(scenario())


def _data(result) -> dict:
    structured = getattr(result, "structuredContent", None)
    payload = structured if structured else json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def test_multimodule_reindex_and_qualified_callers_over_stdio(tmp_path):
    root = tmp_path / "java-modules"
    shutil.copytree(FIXTURE, root)

    async def scenario(session):
        first = await session.call_tool("code_reindex", {"language": "java"})
        second = await session.call_tool("code_reindex", {"language": "java"})

        pom = root / "app" / "pom.xml"
        pom.write_text(
            pom.read_text(encoding="utf-8").replace(
                "</project>", "  <!-- changed -->\n</project>"
            ),
            encoding="utf-8",
        )
        stale = await session.call_tool("code_index_status", {})
        third = await session.call_tool("code_reindex", {"language": "java"})

        callers = await session.call_tool(
            "code_callers",
            {"symbol_id": "app:com.acme.shared.Util#appLabel()"},
        )
        cross = await session.call_tool(
            "code_callers",
            {"symbol_id": "com.acme.core.CoreService#run()"},
        )
        return first, second, stale, third, callers, cross

    first, second, stale, third, callers, cross = _call(root, scenario)

    first_data = _data(first)["data"]
    assert first_data["mode"] == "full"
    assert first_data["files"] == 7
    assert _data(second)["data"]["mode"] == "noop"
    assert _data(stale)["data"]["changes"]["stale"] is True

    third_data = _data(third)["data"]
    assert third_data["mode"] == "full"
    assert "многомодульный" in third_data["fallback_reason"]

    assert [
        item["caller"] for item in _data(callers)["data"]["callers"]
    ] == ["com.acme.app.Main#run()"]
    assert [
        item["caller"] for item in _data(cross)["data"]["callers"]
    ] == ["com.acme.app.Main#run()"]
