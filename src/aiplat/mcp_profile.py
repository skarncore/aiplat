"""Профиль MCP-инструментов: минимальный набор под содержимое проекта.

Сервер запускается в каталоге проекта. Если исходников поддерживаемых языков
нет (документационный проект), граф кода бесполезен: его инструменты не
регистрируются и не занимают контекст модели. Память, задачи и сведения о
проекте доступны всегда.

Профиль фиксируется на время жизни процесса: после появления кода или смены
``AIPLAT_TOOLS`` сервер нужно переподключить.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping

from mcp.server.mcpserver import MCPServer

from .codeintel.registry import count_sources

MEMORY_TOOLS = frozenset(
    {
        "memory_search",
        "memory_add",
        "memory_get",
        "memory_list",
        "memory_supersede",
        "memory_mark_stale",
    }
)
TASK_TOOLS = frozenset(
    {
        "task_create",
        "task_status",
        "task_get",
        "task_list",
        "task_step",
        "task_recover",
        "task_cancel",
        "task_complete",
        "task_result",
    }
)
INFO_TOOLS = frozenset({"code_project_info", "code_index_status"})
CODE_GRAPH_TOOLS = frozenset(
    {
        "code_find_symbol",
        "code_definition",
        "code_callers",
        "code_callees",
        "code_trace",
        "code_dependencies",
        "code_symbol_context",
        "code_reindex",
    }
)

BASE_TOOLS = MEMORY_TOOLS | TASK_TOOLS | INFO_TOOLS
ALL_TOOLS = BASE_TOOLS | CODE_GRAPH_TOOLS
GRAPH_TOOLS = CODE_GRAPH_TOOLS | INFO_TOOLS

PROFILES: dict[str, frozenset[str]] = {
    "memory": MEMORY_TOOLS,
    "base": BASE_TOOLS,
    "all": ALL_TOOLS,
    "graph": GRAPH_TOOLS,
    # Пустой профиль: сервер aiplat-graph в документационном проекте
    # подключается, но не занимает контекст инструментами графа.
    "none": frozenset(),
}

ENV_VAR = "AIPLAT_TOOLS"
DEFAULT_PROFILE = "auto"

# Инструкции должны соответствовать профилю: нельзя предлагать инструменты,
# которых нет в списке. Это и меньше путаницы, и меньше токенов.
PROFILE_INSTRUCTIONS: dict[str, str] = {
    "all": (
        "Локальный анализ кода и память проекта. Символ можно передать в "
        "code_callers/code_callees/code_trace/code_symbol_context по id, имени "
        "или file:line. "
        "Поиск — code_find_symbol (camelCase и snake_case), срез — "
        "code_symbol_context: символ, вызовы и знания. Ответы ограничены по "
        "размеру. Связи с "
        "resolution=external/unresolved или dispatch=interface не доказывают рантайм-вызов: "
        "не выдавай их за факт. Перед запросами проверяй code_index_status; при "
        "stale=true вызови code_reindex."
    ),
    "base": (
        "Память и задачи проекта. Инструменты графа кода в этом проекте "
        "недоступны: нет поддерживаемых исходников. Состояние смотри через "
        "code_project_info и code_index_status, решения сохраняй через memory_add, "
        "поиск — memory_search, задачи — task_create/task_status/task_step, "
        "список задач — task_list."
    ),
    "graph": (
        "Граф кода проекта: только инструменты code_*. ИНСТРУМЕНТЫ ГРАФА "
        "ПОДКЛЮЧЕНЫ НАПРЯМУЮ — вызывай их без search/execute. ПЕРЕД любым "
        "чтением кода (read/grep/shell) найди символ через code_find_symbol "
        "или code_symbol_context; связи и влияние изменений — code_callers, "
        "code_callees, code_trace. read/grep — только после ответа графа "
        "для проверки конкретной строки. Символ можно передать в "
        "code_callers/code_callees/code_trace/code_symbol_context по id, "
        "имени или file:line. Ответы ограничены по размеру. Связи с "
        "resolution=external/unresolved или dispatch=interface не "
        "доказывают рантайм-вызов: не выдавай их за факт. Перед запросами "
        "проверяй code_index_status; при stale=true вызови code_reindex."
    ),
    "none": (
        "В проекте нет поддерживаемых исходников: инструменты графа кода "
        "недоступны. Память и задачи доступны через сервер aiplat."
    ),
    "memory": (
        "Долговременная память проекта. Инструменты графа кода и задач "
        "недоступны. Ищи знания через memory_search, добавляй через memory_add, "
        "читай через memory_get/memory_list, устаревшее помечай memory_mark_stale. "
        "Не выдавай hypothesis за подтверждённое решение."
    ),
}


def has_code_sources(root: str | Path) -> bool:
    """Есть ли в проекте исходники, которые aiplat умеет индексировать."""
    counts = count_sources(Path(root))
    return (
        counts["cpp"] > 0
        or counts["java"] > 0
        or counts["kt"] > 0
        or counts["py"] > 0
        or counts["ts"] > 0
    )


def resolve_profile(
    root: str | Path,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Возвращает имя профиля: ``memory``, ``base``, ``all``.

    ``AIPLAT_TOOLS=auto`` (по умолчанию) выбирает ``base`` для проекта без
    исходников и ``all`` для проекта с кодом. Неизвестное значение не роняет
    сервер: пишется предупреждение в stderr и используется ``auto``.
    """
    values = os.environ if env is None else env
    requested = (values.get(ENV_VAR) or DEFAULT_PROFILE).strip().lower()

    if requested == "graph":
        return "graph" if has_code_sources(root) else "none"
    if requested in PROFILES:
        return requested
    if requested != DEFAULT_PROFILE:
        print(
            f"aiplat: неизвестный {ENV_VAR}={requested!r}; использую {DEFAULT_PROFILE}",
            file=sys.stderr,
        )

    return "all" if has_code_sources(root) else "base"


async def apply_profile(
    server: MCPServer,
    root: str | Path,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Убирает из сервера инструменты, не входящие в выбранный профиль."""
    profile = resolve_profile(root, env=env)
    allowed = PROFILES[profile]
    for tool in await server.list_tools():
        if tool.name not in allowed:
            server.remove_tool(tool.name)
    # Публичного setter у MCPServer нет; instructions живут на low-level server.
    server._lowlevel_server.instructions = PROFILE_INSTRUCTIONS[profile]
    return profile
