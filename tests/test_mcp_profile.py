from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from aiplat.mcp_profile import (
    ALL_TOOLS,
    BASE_TOOLS,
    CODE_GRAPH_TOOLS,
    GRAPH_TOOLS,
    INFO_TOOLS,
    MEMORY_TOOLS,
    resolve_profile,
)

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_docs_project_gets_base_profile(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "base"


def test_python_source_gets_all_profile(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "all"


def test_java_source_gets_all_profile(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "App.java").write_text("class App {}\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "all"


def test_kotlin_source_gets_all_profile(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "all"


def test_graph_profile_for_kotlin_project(tmp_path: Path) -> None:
    (tmp_path / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": "graph"}) == "graph"


def test_cpp_source_gets_all_profile(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.cpp").write_text("int main() {}\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "all"


def test_graph_profile_for_cpp_project(tmp_path: Path) -> None:
    (tmp_path / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": "graph"}) == "graph"


def test_hidden_directories_do_not_count_as_sources(tmp_path: Path) -> None:
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "helper.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={}) == "base"


@pytest.mark.parametrize("profile", ["memory", "base", "all"])
def test_env_override_wins(tmp_path: Path, profile: str) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": profile}) == profile


def test_graph_profile_for_code_project(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": "graph"}) == "graph"


def test_graph_profile_is_empty_for_docs_project(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": "graph"}) == "none"


def test_unknown_env_value_falls_back_to_auto(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert resolve_profile(tmp_path, env={"AIPLAT_TOOLS": "everything"}) == "base"
    assert "AIPLAT_TOOLS" in capsys.readouterr().err


def test_profile_tool_sets_are_consistent() -> None:
    assert len(BASE_TOOLS) == 17
    assert len(ALL_TOOLS) == 25
    assert len(MEMORY_TOOLS) == 6
    assert len(GRAPH_TOOLS) == 10
    assert not BASE_TOOLS & CODE_GRAPH_TOOLS
    assert ALL_TOOLS == BASE_TOOLS | CODE_GRAPH_TOOLS
    assert GRAPH_TOOLS == CODE_GRAPH_TOOLS | INFO_TOOLS
    assert not GRAPH_TOOLS & MEMORY_TOOLS
    assert not CODE_GRAPH_TOOLS & BASE_TOOLS


def _tool_names(root: Path, extra_env: dict[str, str] | None = None) -> set[str]:
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {"AIPLAT_ROOT", "AIPLAT_DB", "AIPLAT_TOOLS", "AIPLAT_AUTO_INDEX"}
    }
    env["AIPLAT_ROOT"] = str(root)
    env.update(extra_env or {})

    async def scenario() -> set[str]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "aiplat.mcp_server"],
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=30)
                tools = await asyncio.wait_for(session.list_tools(), timeout=30)
                return {tool.name for tool in tools.tools}

    return asyncio.run(scenario())


def test_server_hides_code_tools_for_docs_project(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert _tool_names(tmp_path) == BASE_TOOLS


def test_server_exposes_all_tools_for_code_project(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert _tool_names(tmp_path) == ALL_TOOLS


def test_server_honours_env_override(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert _tool_names(tmp_path, {"AIPLAT_TOOLS": "all"}) == ALL_TOOLS


def _instructions(root: Path, extra_env: dict[str, str] | None = None) -> str:
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {"AIPLAT_ROOT", "AIPLAT_DB", "AIPLAT_TOOLS", "AIPLAT_AUTO_INDEX"}
    }
    env["AIPLAT_ROOT"] = str(root)
    env.update(extra_env or {})

    async def scenario() -> str:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "aiplat.mcp_server"],
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                result = await asyncio.wait_for(session.initialize(), timeout=30)
                return result.instructions or ""

    return asyncio.run(scenario())


def test_instructions_follow_base_profile(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    text = _instructions(tmp_path)

    assert "code_find_symbol" not in text
    assert "memory_add" in text
    assert "task_create" in text


def test_instructions_follow_all_profile(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    text = _instructions(tmp_path)

    assert "code_find_symbol" in text
    assert "code_reindex" in text


def test_instructions_follow_memory_profile(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    text = _instructions(tmp_path, {"AIPLAT_TOOLS": "memory"})

    assert "memory_search" in text
    assert "task_create" not in text
    assert "code_find_symbol" not in text


def test_server_exposes_only_graph_tools_for_graph_profile(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert _tool_names(tmp_path, {"AIPLAT_TOOLS": "graph"}) == GRAPH_TOOLS


def test_graph_profile_exposes_no_tools_for_docs_project(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Документ\n", encoding="utf-8")

    assert _tool_names(tmp_path, {"AIPLAT_TOOLS": "graph"}) == set()
    text = _instructions(tmp_path, {"AIPLAT_TOOLS": "graph"})
    assert "code_find_symbol" not in text


def test_instructions_follow_graph_profile(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    text = _instructions(tmp_path, {"AIPLAT_TOOLS": "graph"})

    assert "code_find_symbol" in text
    assert "ПОДКЛЮЧЕНЫ НАПРЯМУЮ" in text
    assert "memory_add" not in text
