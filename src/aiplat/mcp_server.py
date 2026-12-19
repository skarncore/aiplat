"""MCP-сервер: доступ агентов к графу кода и знаниям проекта.

Запуск (stdio, без сетевого слушателя):

    python -m aiplat.mcp_server --root /path/to/project

Изоляция: если задан ``AIPLAT_ROOT`` (или ``--root``), сервер обслуживает только
этот проект и отвергает запросы к другим. Без него корнем считается текущий
каталог, а ``project`` в аргументах может указать другой зарегистрированный
проект — но только явно.

Если задан ``AIPLAT_AUTO_INDEX=1``, сервер при первом обращении сам создаёт
состояние проекта и индексирует его. Это позволяет запускать OpenCode в любом
каталоге, не подготавливая ``.aiplat/state.db`` вручную.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .codeintel import (
    AdapterUnavailable,
    CodeIntel,
    count_sources,
    detect_language,
    reindex_project,
    source_count_for,
)
from .codeintel.lock import index_lock
from .mcp_profile import apply_profile
from .memory import CONFIRMED, HYPOTHESIS, SqliteMemory
from .models import Project, TaskStatus
from .orchestrator import Engine, plan_from_dicts
from .storage import Database
from .tasks import TaskRepository

MAX_LIMIT = 200
MAX_DEPTH = 10

server = MCPServer(
    name="aiplat",
    version="0.1.0",
    instructions=(
        "Локальный анализ кода и память проекта. Символ можно передать в "
        "code_callers/code_callees/code_trace по id, имени или file:line. "
        "Поиск — code_find_symbol (camelCase и snake_case), срез — "
        "code_symbol_context: символ, вызовы и знания. Ответы ограничены по "
        "размеру. Связи с "
        "resolution=external/unresolved или dispatch=interface не доказывают рантайм-вызов: "
        "не выдавай их за факт. Перед запросами проверяй code_index_status; при "
        "stale=true вызови code_reindex."
    ),
)


@dataclass
class Service:
    db: Database
    project: Project
    intel: CodeIntel
    memory: SqliteMemory
    repo: TaskRepository


def _ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _error(error: Exception) -> dict[str, Any]:
    """Доменная ошибка: ожидаемый ответ, а не сбой инструмента.

    Такие ошибки остаются ``isError=false``: «не найдено» или «неверный
    аргумент» — нормальный результат, который не надо ретраить.
    """
    message = str(error)
    if isinstance(error, KeyError):
        message = message.strip("'\"")
        code = "not_found"
    elif isinstance(error, ValueError):
        code = "invalid_argument"
    elif isinstance(error, PermissionError):
        code = "forbidden"
    elif isinstance(error, FileNotFoundError):
        code = "not_found"
    elif isinstance(error, RuntimeError):
        code = "invalid_state"
    else:
        code = "error"
    return {
        "ok": False,
        "error": message,
        "type": type(error).__name__,
        "error_code": code,
    }


def _resolve_root(project: str) -> Path:
    """Резолвит project без склейки cwd + basename.

    Поддерживаются:
    * пустой project — AIPLAT_ROOT или cwd;
    * абсолютный путь;
    * относительный путь/`../`;
    * basename текущего проекта (`project-a` при cwd=.../project-a);
    * basename проекта-соседа (`project-a` при cwd=.../setup-workspace).
    * `prj_...` — требует AIPLAT_DB, иначе понятная ошибка.
    """
    raw = (project or "").strip()
    cwd = Path.cwd().resolve()
    pinned_raw = os.environ.get("AIPLAT_ROOT")
    pinned = Path(pinned_raw).expanduser().resolve() if pinned_raw else None

    if raw.startswith("prj_") and pinned is None:
        if not os.environ.get("AIPLAT_DB"):
            raise ValueError(
                "для запроса по project_id нужен AIPLAT_DB: "
                "передайте абсолютный путь проекта или задайте общую БД"
            )
        return cwd

    if not raw:
        return pinned or cwd

    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (cwd / candidate).resolve()

    if pinned is not None:
        if resolved == pinned:
            return pinned
        if not candidate.is_absolute() and candidate.name == pinned.name:
            return pinned
        raise PermissionError(
            "сервер закреплён за проектом "
            f"{pinned}; запрос к {raw} отклонён. "
            "Передайте путь закреплённого проекта или уберите AIPLAT_ROOT"
        )

    if resolved.is_dir():
        return resolved

    # `project-a` при cwd=.../project-a: не .../project-a/project-a, а сам cwd.
    if not candidate.is_absolute() and len(candidate.parts) == 1:
        if candidate.name == cwd.name:
            return cwd
        # `project-a` при cwd=.../project-a/backend или .../setup-workspace:
        # ищем проект среди cwd и родителей.
        for base in (cwd, *cwd.parents):
            probe = (base / candidate).resolve()
            if probe.is_dir() and probe.name == candidate.name:
                return probe

    return resolved


def _database_path(root: Path) -> Path:
    override = os.environ.get("AIPLAT_DB")
    if override:
        return Path(override).expanduser()
    return root / ".aiplat" / "state.db"


def _auto_index_enabled() -> bool:
    return os.environ.get("AIPLAT_AUTO_INDEX", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _auto_reindex_enabled() -> bool:
    return os.environ.get("AIPLAT_AUTO_REINDEX", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _outstanding(changes: dict[str, Any]) -> int:
    """Сколько файлов реально требуют внимания (stale-флаг не считается)."""
    return sum(
        len(items) for items in changes.values() if isinstance(items, list)
    )


def _needs_reindex(
    db: Database, project_id: str, root: Path, status: dict[str, Any]
) -> bool:
    if not status.get("indexed"):
        return True
    if status.get("mode") == "docs":
        counts = count_sources(root)
        return (
            counts["py"]
            + counts["java"]
            + counts["ts"]
            + counts["kt"]
            + counts["cpp"]
            > 0
        )
    if status.get("files", 0) == 0:
        return True

    # Язык мог быть выбран до появления кода (или до появления адаптера).
    detected = detect_language(root)
    current = status.get("language")
    if (
        current in ("cpp", "java", "kotlin", "python", "typescript", "polyglot")
        and detected != current
    ):
        if detected == "polyglot" or current == "polyglot":
            return True
        counts = count_sources(root)
        detected_count = source_count_for(counts, detected)
        current_count = source_count_for(counts, current)
        if detected_count >= 5 and detected_count >= 2 * max(1, current_count):
            return True

    if not _auto_reindex_enabled():
        return False
    changes = CodeIntel(db).check_stale(project_id)
    outstanding = _outstanding(changes)
    # Большие расхождения не чиним молча: это уже решение пользователя.
    return 0 < outstanding <= 200


@contextmanager
def _ensure_index(
    db: Database,
    project: Project,
    root: Path,
    db_path: Path,
) -> None:
    """Доводит индекс до пригодного состояния: пустой, устаревший, не тот язык.

    Повторный вызов без изменений — no-op. Большие расхождения не чинятся
    молча: для них нужен явный ``code_reindex``.
    """
    with index_lock(db_path):
        status = CodeIntel(db).status(project.id)
        if not _needs_reindex(db, project.id, root, status):
            return
        reindex_project(db, project.id, root, language="auto", incremental=True)


@contextmanager
def _service(
    project: str = "",
    *,
    create: bool = False,
    init_db: bool = False,
) -> Iterator[Service]:
    """Открывает состояние проекта и гарантированно закрывает соединение."""
    root = _resolve_root(project)
    if not root.is_dir():
        raise FileNotFoundError(
            f"каталог проекта не найден: {root}. "
            "Передайте абсолютный путь проекта или запустите из его корня"
        )
    db_path = _database_path(root)
    auto = _auto_index_enabled()
    if not db_path.is_file():
        if not (init_db or auto):
            raise FileNotFoundError(
                f"состояние проекта не найдено: {db_path}. "
                f"Выполните: aiplat index --root {root}"
            )
        if not root.is_dir():
            raise FileNotFoundError(f"каталог проекта не найден: {root}")

    db = Database(db_path)
    try:
        repo = TaskRepository(db)
        pinned = bool(os.environ.get("AIPLAT_ROOT"))

        if project.startswith("prj_") and not pinned:
            if not os.environ.get("AIPLAT_DB"):
                raise ValueError("для запроса по id проекта задайте AIPLAT_DB")
            found = repo.get_project(project)
            root = Path(found.root_path)
            if auto:
                _ensure_index(db, found, root, db_path)
        else:
            found = repo.get_project_by_root(str(root))
            if found is None:
                if not (create or auto):
                    raise FileNotFoundError(
                        f"проект не зарегистрирован: {root}. "
                        f"Выполните: aiplat index --root {root}"
                    )
                found = repo.create_project(root.name, str(root))
                if auto:
                    _ensure_index(db, found, root, db_path)
            elif auto:
                _ensure_index(db, found, root, db_path)

        yield Service(
            db=db,
            project=found,
            intel=CodeIntel(db),
            memory=SqliteMemory(db),
            repo=repo,
        )
    finally:
        db.close()


T = TypeVar("T")


def _call(
    project: str,
    action: Callable[[Service], T],
    *,
    create: bool = False,
    init_db: bool = False,
) -> dict[str, Any]:
    try:
        with _service(project, create=create, init_db=init_db) as service:
            return _ok(action(service))
    except AdapterUnavailable as error:
        # Нет JDK/Node/исходников: это не доменный ответ, а сбой окружения.
        raise ToolError(f"{type(error).__name__}: {error}") from error
    except (
        KeyError,
        ValueError,
        PermissionError,
        FileNotFoundError,
        RuntimeError,
    ) as error:
        # Ожидаемые доменные ответы: агент видит ok=false, но это не сбой.
        return _error(error)
    except ToolError:
        raise
    except Exception as error:  # noqa: BLE001 — сбой инструмента должен быть isError=true
        raise ToolError(f"{type(error).__name__}: {error}") from error


@server.tool()
def code_project_info(project: str = "", full: bool = False) -> dict[str, Any]:
    """Информация о проекте: корень, язык, адаптер, размеры индекса, покрытие.

    По умолчанию classpath отдаётся кратко; full=true — полностью.
    """
    return _call(project, lambda service: _project_info(service, full=full))


@server.tool()
def code_find_symbol(
    name: str = "",
    project: str = "",
    kind: str | None = None,
    limit: int = 20,
    query: str = "",
) -> dict[str, Any]:
    """Найти символ по имени (name или query) или полному имени. kind: class|interface|method|constructor|field."""
    name = (name or query).strip()
    if not name:
        raise ValueError("нужен name или query")
    return _call(
        project,
        lambda service: _found(
            service.intel.find_symbol(
                service.project.id, name, kind=kind, limit=min(max(limit, 1), MAX_LIMIT)
            )
        ),
    )


@server.tool()
def code_definition(file: str, line: int, project: str = "") -> dict[str, Any]:
    """Определение символа по позиции: файл (относительно корня) и номер строки."""
    return _call(
        project,
        lambda service: _definition(service, file, int(line)),
    )


@server.tool()
def code_callers(
    symbol_id: str = "",
    project: str = "",
    limit: int = 20,
    symbol: str = "",
    scope: str = "",
) -> dict[str, Any]:
    """Кто вызывает: symbol_id/имя/file:line; scope; unresolved_references."""
    return _call(
        project,
        lambda service: _callers(service, symbol_id, limit, symbol, scope),
    )


@server.tool()
def code_callees(
    symbol_id: str = "",
    project: str = "",
    limit: int = 20,
    symbol: str = "",
    scope: str = "",
) -> dict[str, Any]:
    """Кого вызывает: symbol_id/имя/file:line; scope; summary."""
    return _call(
        project,
        lambda service: _callees(service, symbol_id, limit, symbol, scope),
    )


@server.tool()
def code_trace(
    symbol_id: str = "",
    project: str = "",
    direction: str = "callees",
    depth: int = 3,
    limit: int = 100,
    symbol: str = "",
) -> dict[str, Any]:
    """Цепочка вызовов: direction, depth; symbol_id или имя/file:line."""
    return _call(
        project,
        lambda service: _trace(
            service, symbol_id, direction, depth, limit, symbol
        ),
    )


@server.tool()
def code_dependencies(
    project: str = "",
    file: str | None = None,
    module: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Импорты и связи файла или модуля (входящие и исходящие)."""
    return _call(
        project,
        lambda service: service.intel.dependencies(
            service.project.id,
            file_path=file,
            module=module,
            limit=min(max(limit, 1), MAX_LIMIT),
        ),
    )


@server.tool()
def code_symbol_context(
    symbol_id: str = "",
    project: str = "",
    knowledge_limit: int = 5,
    edge_limit: int = 20,
    symbol: str = "",
    name: str = "",
) -> dict[str, Any]:
    """Символ, вызовы, знания и связи: renders, hook, route.

    Принимает symbol_id или symbol/name: id, имя, file:line или путь к файлу.
    Для пути к файлу без строки возвращаются кандидаты-символы этого файла.
    symbol_found=false означает, что индекс изменился, а знания о символе
    сохранились; это не доказательство существования символа сейчас.
    """
    reference = (symbol or name).strip()
    if not symbol_id:
        def action(service: Service) -> dict[str, Any]:
            if not reference:
                raise ValueError("нужен symbol_id, symbol или name")
            return _symbol_context_ref(
                service, reference, knowledge_limit, edge_limit
            )

        return _call(project, action)
    return _call(
        project,
        lambda service: _symbol_context(
            service, symbol_id, knowledge_limit, edge_limit
        ),
    )


@server.tool()
def code_index_status(project: str = "", full: bool = False) -> dict[str, Any]:
    """Состояние индекса и обнаружение изменений исходников.

    По умолчанию изменения и classpath отдаются кратко; full=true — полностью.
    """
    return _call(
        project,
        lambda service: _index_status(service, full=full),
    )


@server.tool()
def code_reindex(
    project: str = "",
    classpath: str | None = None,
    language: str = "auto",
    incremental: bool = True,
    source_roots: str | None = None,
) -> dict[str, Any]:
    """Переиндексировать проект. language: auto|cpp|java|kotlin|python|typescript|polyglot; classpath и source_roots — через os.pathsep.

    source_roots задаёт каталоги исходников явно (например, `src:tests`).
    Явный набор сохраняется в состоянии проекта и используется следующими
    полными переиндексациями. Без параметра действует прежний набор, а при
    первом индексировании — автообнаружение.

    incremental=true: при отсутствии изменений индекс не пересобирается; для
    Python неизменный набор символов обновляется по файлам, иначе выполняется
    полная индексация. Если состояния проекта ещё нет, создаёт его вместе с
    записью проекта.
    """
    return _call(
        project,
        lambda service: _reindex(
            service, classpath, language, incremental, source_roots
        ),
        create=True,
        init_db=True,
    )


@server.tool()
def task_create(
    goal: str = "",
    steps: list[dict[str, Any]] | None = None,
    project: str = "",
    acceptance: str | None = None,
    max_attempts: int = 3,
    max_total_steps: int = 200,
    title: str = "",
) -> dict[str, Any]:
    """Создать задачу с планом. steps: [{id,title,kind,depends_on,input,max_attempts}].

    goal можно передать как title. Задача создаётся в статусе pending; шаги
    выполняет агент через task_step.
    """
    goal = (goal or title or "").strip()

    def action(service: Service) -> dict[str, Any]:
        if not goal:
            raise ValueError("нужен goal или title")
        if not steps:
            raise ValueError("нужен steps: список шагов плана")
        return _task_create(
            service, goal, steps, acceptance, max_attempts, max_total_steps
        )

    return _call(project, action, create=True)


@server.tool()
def task_status(task_id: str = "", project: str = "") -> dict[str, Any]:
    """Состояние задачи: шаги, готовые к запуску, счётчики и последние события.

    Без task_id возвращает последнюю созданную задачу проекта.
    """
    return _call(
        project,
        lambda service: _task_view(service, _resolve_task_id(service, task_id)),
    )


@server.tool()
def task_get(task_id: str = "", project: str = "") -> dict[str, Any]:
    """Прочитать задачу по id; алиас task_status (без id — последняя)."""
    return task_status(task_id, project)


@server.tool()
def task_list(
    project: str = "",
    status: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Список задач проекта; status: pending|running|done|failed|cancelled."""
    return _call(project, lambda service: _task_list(service, status, limit))


@server.tool()
def task_step(
    task_id: str,
    step_id: str,
    action: str,
    project: str = "",
    output: Any = None,
    error: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Переход шага: start|complete|fail|skip.

    start атомарно захватывает готовый шаг и учитывает попытку до работы.
    complete принимает output (объект; строка, список или число оборачиваются
    в {"value": ...}), fail — error, skip — reason.
    """
    if output is not None and not isinstance(output, dict):
        output = {"value": output}
    return _call(
        project,
        lambda service: _task_step(
            service, task_id, step_id, action, output, error, reason
        ),
    )


@server.tool()
def task_recover(task_id: str, project: str = "") -> dict[str, Any]:
    """Вернуть прерванные (running) шаги в работу после падения агента."""
    return _call(project, lambda service: _task_recover(service, task_id))


@server.tool()
def task_cancel(task_id: str, project: str = "", reason: str = "") -> dict[str, Any]:
    """Отменить задачу: незавершённые шаги блокируются, состояние сохраняется."""
    return _call(project, lambda service: _task_cancel(service, task_id, reason))


@server.tool()
def task_complete(
    task_id: str = "",
    summary: str = "",
    result: Any = None,
    acceptance_met: bool | None = None,
    acceptance_note: str = "",
    project: str = "",
) -> dict[str, Any]:
    """Зафиксировать результат задачи.

    result — JSON-объект; строка, список или число оборачиваются в {"value": ...}.
    Для незавершённой задачи требует, чтобы все шаги были терминальны. Для
    done добавляет ревизию результата, не меняя статус.
    """
    if result is not None and not isinstance(result, dict):
        result = {"value": result}
    return _call(
        project,
        lambda service: _task_complete(
            service,
            task_id,
            summary,
            result,
            acceptance_met,
            acceptance_note,
        ),
    )


@server.tool()
def task_result(
    task_id: str = "",
    history: bool = False,
    limit: int = 10,
    project: str = "",
) -> dict[str, Any]:
    """Результат задачи: последняя ревизия или история."""
    return _call(
        project,
        lambda service: _task_result(service, task_id, history, limit),
    )


@server.tool()
def memory_search(
    query: str = "",
    project: str = "",
    limit: int = 10,
    symbol_id: str = "",
    include_stale: bool = False,
) -> dict[str, Any]:
    """Найти знания проекта. Можно ограничить одним symbol_id."""
    return _call(
        project,
        lambda service: _memory_items(
            service, query, limit, symbol_id, include_stale
        ),
    )


@server.tool()
def memory_get(
    knowledge_id: str = "", project: str = "", id: str = ""
) -> dict[str, Any]:
    """Прочитать одно знание по id; id — алиас knowledge_id."""

    def action(service: Service) -> dict[str, Any]:
        ref = (knowledge_id or id).strip()
        if not ref:
            raise ValueError("для memory_get нужен knowledge_id")
        return service.memory.get(service.project.id, ref).to_dict()

    return _call(project, action)


@server.tool()
def memory_list(
    kind: str = "",
    status: str = "",
    decision_id: str = "",
    source_ref: str = "",
    limit: int = 20,
    include_stale: bool = False,
    project: str = "",
) -> dict[str, Any]:
    """Список знаний проекта с фильтрами; без query, но с kind/status/decision_id."""
    return _call(
        project,
        lambda service: _memory_list(
            service,
            kind,
            status,
            decision_id,
            source_ref,
            limit,
            include_stale,
        ),
    )


@server.tool()
def memory_supersede(
    knowledge_id: str = "",
    statement: str = "",
    reason: str = "",
    kind: str = "",
    confirmed: bool | None = None,
    source_ref: str | None = None,
    meta: dict[str, Any] | None = None,
    project: str = "",
    id: str = "",
    text: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Заменить знание новой формулировкой; старое станет stale.

    id — алиас knowledge_id; text/title — алиасы statement.
    """
    knowledge_id = knowledge_id or id
    statement = statement or text or title
    return _call(
        project,
        lambda service: _memory_supersede(
            service,
            knowledge_id,
            statement,
            reason,
            kind,
            confirmed,
            source_ref,
            meta,
        ),
    )


@server.tool()
def memory_mark_stale(
    knowledge_id: str = "",
    reason: str = "",
    superseded_by: str = "",
    project: str = "",
    id: str = "",
) -> dict[str, Any]:
    """Пометить знание устаревшим, не создавая замену. id — алиас knowledge_id."""
    knowledge_id = knowledge_id or id
    return _call(
        project,
        lambda service: _memory_mark_stale(
            service, knowledge_id, reason, superseded_by
        ),
    )


@server.tool()
def memory_add(
    statement: str = "",
    project: str = "",
    kind: str = "fact",
    confirmed: bool = False,
    source_ref: str | None = None,
    symbol_id: str | None = None,
    meta: dict[str, Any] | None = None,
    decision_id: str = "",
    title: str = "",
    text: str = "",
) -> dict[str, Any]:
    """Сохранить знание. По умолчанию — гипотеза; confirmed=true только для проверенного.

    statement можно передать как text или title. `meta` сохраняется как есть;
    `decision_id` дублируется в `meta.decision_id`. Если подтверждённое решение
    с тем же `decision_id` уже есть, новая формулировка заменяет его через
    supersede, а точный дубль возвращается без новой записи.
    """
    statement = statement or text or title
    return _call(
        project,
        lambda service: _memory_add(
            service,
            statement,
            kind,
            confirmed,
            source_ref,
            symbol_id,
            meta,
            decision_id,
        ),
    )


# ── действия, вынесенные из лямбд ───────────────────────────────────────


def _found(symbols: list[dict[str, Any]]) -> dict[str, Any]:
    # items — совместимый алиас symbols: агенты в Code Mode часто читают items.
    return {"count": len(symbols), "symbols": symbols, "items": symbols}


def _definition(service: Service, file: str, line: int) -> dict[str, Any]:
    symbol = service.intel.definition(service.project.id, file, line)
    if symbol is None:
        return {"found": False, "file": file, "line": line}
    return {"found": True, "symbol": symbol}


def _resolve_ref(service: Service, symbol_id: str, symbol: str) -> dict[str, Any]:
    reference = (symbol or symbol_id or "").strip()
    if not reference:
        raise ValueError("нужен symbol_id или symbol")
    resolved = service.intel.resolve_reference(service.project.id, reference)
    resolved["reference"] = reference
    return resolved


def _scope_value(scope: str) -> str | None:
    value = (scope or "").strip().lower()
    if value in ("", "all"):
        return None
    if value not in ("prod", "test", "docs"):
        raise ValueError("scope должен быть all, prod, test или docs")
    return value


def _callers(
    service: Service,
    symbol_id: str,
    limit: int,
    symbol: str = "",
    scope: str = "",
) -> dict[str, Any]:
    scope_value = _scope_value(scope)
    resolved = _resolve_ref(service, symbol_id, symbol)
    if "symbol" not in resolved:
        return {
            "symbol": resolved["reference"],
            "match": resolved["match"],
            "count": 0,
            "total": 0,
            "truncated": False,
            "callers": [],
            "candidates": resolved.get("candidates", []),
            "unresolved_references": 0,
            "unresolved_samples": [],
            "unresolved_scopes": {"prod": 0, "test": 0, "docs": 0},
            "scope": scope_value or "all",
            "scopes": {"prod": 0, "test": 0, "docs": 0},
        }
    target = resolved["symbol"]["id"]
    callers = service.intel.callers(
        service.project.id,
        target,
        limit=min(max(limit, 1), MAX_LIMIT),
        scope=scope_value,
    )
    references = service.intel.unresolved_references(
        service.project.id, target, scope=scope_value
    )
    total = service.intel.incoming_count(
        service.project.id, target, scope=scope_value
    )
    return {
        "symbol": target,
        "match": resolved["match"],
        "count": len(callers),
        "total": total,
        "truncated": total > len(callers),
        "callers": callers,
        "unresolved_references": references["count"],
        "unresolved_samples": references["samples"],
        "unresolved_scopes": references["scopes"],
        "scope": scope_value or "all",
        "scopes": service.intel.scope_counts(service.project.id, target, "in"),
    }


def _callees(
    service: Service,
    symbol_id: str,
    limit: int,
    symbol: str = "",
    scope: str = "",
) -> dict[str, Any]:
    scope_value = _scope_value(scope)
    resolved = _resolve_ref(service, symbol_id, symbol)
    if "symbol" not in resolved:
        return {
            "symbol": resolved["reference"],
            "match": resolved["match"],
            "count": 0,
            "total": 0,
            "truncated": False,
            "callees": [],
            "candidates": resolved.get("candidates", []),
            "summary": {"exact": 0, "unresolved": 0, "external": 0},
            "scope": scope_value or "all",
            "scopes": {"prod": 0, "test": 0, "docs": 0},
        }
    target = resolved["symbol"]["id"]
    callees = service.intel.callees(
        service.project.id,
        target,
        limit=min(max(limit, 1), MAX_LIMIT),
        scope=scope_value,
    )
    total = service.intel.outgoing_count(
        service.project.id, target, scope=scope_value
    )
    return {
        "symbol": target,
        "match": resolved["match"],
        "count": len(callees),
        "total": total,
        "truncated": total > len(callees),
        "callees": callees,
        "summary": service.intel.outgoing_summary(
            service.project.id, target, scope=scope_value
        ),
        "scope": scope_value or "all",
        "scopes": service.intel.scope_counts(service.project.id, target, "out"),
    }


def _trace(
    service: Service,
    symbol_id: str,
    direction: str,
    depth: int,
    limit: int,
    symbol: str = "",
) -> dict[str, Any]:
    resolved = _resolve_ref(service, symbol_id, symbol)
    if "symbol" not in resolved:
        return {
            "symbol": resolved["reference"],
            "match": resolved["match"],
            "root": None,
            "nodes": [],
            "edges": [],
            "truncated": False,
            "candidates": resolved.get("candidates", []),
        }
    target = resolved["symbol"]["id"]
    result = service.intel.trace(
        service.project.id,
        target,
        direction=direction,
        depth=min(max(int(depth), 1), MAX_DEPTH),
        limit=min(max(limit, 1), MAX_LIMIT),
    )
    result["match"] = resolved["match"]
    return result


def _compact_index(index: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """Краткий статус без полного списка classpath.

    Полный список нужен редко: он занимает тысячи токенов и почти всегда
    содержит пути, которые агент не использует. full=true возвращает как есть.
    """
    if full or "classpath" not in index:
        return index
    classpath = index.get("classpath") or []
    compact = {
        key: value
        for key, value in index.items()
        if key != "classpath"
    }
    compact["classpath_count"] = len(classpath)
    compact["classpath_sample"] = list(classpath[:8])
    compact["classpath_truncated"] = len(classpath) > 8
    return compact


def _compact_changes(changes: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """Краткие изменения: stale, счётчики и небольшой пример."""
    if full:
        return changes
    result: dict[str, Any] = {"stale": bool(changes.get("stale"))}
    sample: dict[str, list[Any]] = {}
    for key in ("changed", "deleted", "added"):
        items = changes.get(key) or []
        if not isinstance(items, list):
            continue
        result[key] = len(items)
        if items:
            sample[key] = items[:10]
    if sample:
        result["sample"] = sample
    return result


def _index_status(service: Service, *, full: bool = False) -> dict[str, Any]:
    # Сначала проверяем диск: check_stale обновляет флаг, затем читаем его.
    changes = service.intel.check_stale(service.project.id)
    index = service.intel.status(service.project.id)
    return {
        "project_id": service.project.id,
        "index": _compact_index(index, full=full),
        "changes": _compact_changes(changes, full=full),
        "coverage": _coverage(index, changes),
        "resolution_rate": _resolution_rate(index),
        "internal_resolution_rate": _internal_resolution_rate(index),
        "missing_files": _outstanding(changes),
    }


def _coverage(index: dict[str, Any], changes: dict[str, list[str]]) -> float | None:
    if index.get("mode") == "docs":
        return None
    files = int(index.get("files") or 0)
    if files == 0:
        return 0.0
    added = len(changes.get("added", []))
    return round(files / max(1, files + added), 3)


def _resolution_rate(index: dict[str, Any]) -> float | None:
    calls = int(index.get("calls") or 0)
    if calls == 0:
        return None
    unresolved = int(index.get("unresolved_calls") or 0)
    return round(1 - unresolved / calls, 3)


def _internal_resolution_rate(index: dict[str, Any]) -> float | None:
    """Точность по коду проекта: внешние вызовы не портят знаменатель."""
    calls = int(index.get("calls") or 0)
    external = int(index.get("external_calls") or 0)
    unresolved = int(index.get("unresolved_calls") or 0)
    internal_calls = calls - external
    if internal_calls <= 0:
        return None
    exact = calls - unresolved
    return round(exact / internal_calls, 3)


def _project_info(service: Service, *, full: bool = False) -> dict[str, Any]:
    changes = service.intel.check_stale(service.project.id)
    index = service.intel.status(service.project.id)
    return {
        "project_id": service.project.id,
        "name": service.project.name,
        "root": service.project.root_path,
        "index": _compact_index(index, full=full),
        "coverage": _coverage(index, changes),
        "resolution_rate": _resolution_rate(index),
        "internal_resolution_rate": _internal_resolution_rate(index),
        "missing_files": _outstanding(changes),
        "changes": {
            "changed": len(changes.get("changed", [])),
            "deleted": len(changes.get("deleted", [])),
            "added": len(changes.get("added", [])),
        },
    }


def _memory_items(
    service: Service,
    query: str,
    limit: int,
    symbol_id: str = "",
    include_stale: bool = False,
) -> dict[str, Any]:
    linked = (symbol_id or "").strip() or None
    items = service.memory.search(
        service.project.id,
        query or None,
        symbol_id=linked,
        limit=min(max(limit, 1), 100),
        include_stale=include_stale,
    )
    payload: dict[str, Any] = {
        "count": len(items),
        "items": [item.to_dict() for item in items],
    }
    if linked:
        payload["symbol_id"] = linked
        payload["symbol_found"] = (
            service.intel.get_symbol(service.project.id, linked) is not None
        )
    return payload


def _memory_add(
    service: Service,
    statement: str,
    kind: str,
    confirmed: bool,
    source_ref: str | None,
    symbol_id: str | None,
    meta: dict[str, Any] | None,
    decision_id: str,
) -> dict[str, Any]:
    linked = (symbol_id or "").strip() or None
    if (
        linked is not None
        and service.intel.get_symbol(service.project.id, linked) is None
    ):
        raise KeyError(f"символ не найден: {linked}")

    text = (statement or "").strip()
    if not text:
        raise ValueError("statement не может быть пустым")
    merged = dict(meta or {})
    decision = (decision_id or "").strip()
    if decision:
        merged["decision_id"] = decision

    warnings: list[str] = []
    if confirmed and not (source_ref or "").strip():
        warnings.append("confirmed без source_ref: происхождение не зафиксировано")
    if kind == "decision" and not decision:
        warnings.append("decision без decision_id: связь с журналом решений не задана")

    status = CONFIRMED if confirmed else HYPOTHESIS
    existing = (
        service.memory.find_by_decision(service.project.id, decision)
        if decision
        else None
    )
    if existing is not None and existing.statement.strip() == text:
        payload = existing.to_dict()
        payload["duplicate"] = True
        payload["warnings"] = warnings
        return payload

    if existing is not None and existing.status == CONFIRMED and not confirmed:
        payload = existing.to_dict()
        payload["duplicate"] = True
        payload["warnings"] = warnings + [
            "решение уже подтверждено; черновик не записан"
        ]
        return payload

    if existing is not None:
        merged["supersedes"] = existing.id
        kwargs: dict[str, Any] = {
            "kind": kind,
            "status": status,
            "source_type": "agent",
            "source_ref": source_ref,
            "meta": merged,
        }
        if linked:
            kwargs["symbol_id"] = linked
        replacement = service.memory.supersede(
            service.project.id,
            existing.id,
            text,
            **kwargs,
        )
        payload = replacement.to_dict()
        payload["superseded"] = existing.id
        payload["warnings"] = warnings
        return payload

    payload = service.memory.add(
        service.project.id,
        text,
        kind=kind,
        status=status,
        source_type="agent",
        source_ref=source_ref,
        meta=merged or None,
        symbol_id=linked,
    ).to_dict()
    payload["warnings"] = warnings
    return payload


def _memory_list(
    service: Service,
    kind: str,
    status: str,
    decision_id: str,
    source_ref: str,
    limit: int,
    include_stale: bool,
) -> dict[str, Any]:
    status = (status or "").strip()
    include = include_stale or status == "stale"
    items = service.memory.search(
        service.project.id,
        None,
        kinds=[kind.strip()] if kind.strip() else None,
        statuses=[status] if status else None,
        decision_id=decision_id.strip() or None,
        source_ref=source_ref.strip() or None,
        limit=min(max(limit, 1), 100),
        include_stale=include,
    )
    return {"count": len(items), "items": [item.to_dict() for item in items]}


def _memory_supersede(
    service: Service,
    knowledge_id: str,
    statement: str,
    reason: str,
    kind: str,
    confirmed: bool | None,
    source_ref: str | None,
    meta: dict[str, Any] | None,
) -> dict[str, Any]:
    old_id = (knowledge_id or "").strip()
    if not old_id:
        raise ValueError("для memory_supersede нужен knowledge_id")
    text = (statement or "").strip()
    if not text:
        raise ValueError("statement не может быть пустым")
    old = service.memory.get(service.project.id, old_id)

    merged = dict(old.meta)
    merged.update(meta or {})
    merged["supersedes"] = old.id
    if reason.strip():
        merged["supersede_reason"] = reason.strip()
    status = CONFIRMED if old.status == CONFIRMED else HYPOTHESIS
    if confirmed is True:
        status = CONFIRMED
    elif confirmed is False:
        status = HYPOTHESIS

    replacement = service.memory.supersede(
        service.project.id,
        old.id,
        text,
        kind=(kind.strip() or old.kind),
        status=status,
        source_type="agent",
        source_ref=source_ref if source_ref is not None else old.source_ref,
        meta=merged,
    )
    payload = replacement.to_dict()
    payload["superseded"] = old.id
    return payload


def _memory_mark_stale(
    service: Service,
    knowledge_id: str,
    reason: str,
    superseded_by: str,
) -> dict[str, Any]:
    old_id = (knowledge_id or "").strip()
    if not old_id:
        raise ValueError("для memory_mark_stale нужен knowledge_id")
    updated = service.memory.mark_stale(
        service.project.id,
        old_id,
        superseded_by=(superseded_by or "").strip() or None,
        reason=reason.strip() or None,
    )
    payload = updated.to_dict()
    payload["marked_stale"] = True
    return payload


def _symbol_context_ref(
    service: Service,
    reference: str,
    knowledge_limit: int,
    edge_limit: int,
) -> dict[str, Any]:
    resolved = service.intel.resolve_reference(service.project.id, reference)
    if "symbol" in resolved:
        return _symbol_context(
            service, resolved["symbol"]["id"], knowledge_limit, edge_limit
        )
    candidates = resolved.get("candidates", [])
    payload: dict[str, Any] = {
        "symbol_id": reference,
        "match": resolved.get("match", "not_found"),
        "candidates": candidates,
        "symbol_found": False,
        "symbol": None,
        "callers": [],
        "callees": [],
        "knowledge": [],
        "knowledge_count": 0,
        "knowledge_returned": 0,
        "stale_knowledge_count": 0,
        "knowledge_limit": knowledge_limit,
    }
    if resolved.get("file"):
        payload["file"] = resolved["file"]
        payload["candidates_total"] = resolved.get("total", len(candidates))
    if candidates:
        payload["hint"] = (
            "выберите symbol из candidates и передайте его id или file:line"
        )
    return payload


def _symbol_context(
    service: Service,
    symbol_id: str,
    knowledge_limit: int,
    edge_limit: int,
) -> dict[str, Any]:
    symbol_id = symbol_id.strip()
    if not symbol_id:
        raise ValueError("symbol_id не может быть пустым")
    knowledge_limit = min(max(knowledge_limit, 1), 50)
    edge_limit = min(max(edge_limit, 1), MAX_LIMIT)

    symbol = service.intel.get_symbol(service.project.id, symbol_id)
    knowledge = service.memory.search(
        service.project.id,
        symbol_id=symbol_id,
        limit=knowledge_limit,
    )
    knowledge_total = service.memory.count_for_symbol(
        service.project.id, symbol_id
    )
    stale_total = (
        service.memory.count_for_symbol(
            service.project.id, symbol_id, include_stale=True
        )
        - knowledge_total
    )
    if symbol is None and not knowledge and stale_total == 0:
        raise KeyError(f"символ не найден: {symbol_id}")

    changes = service.intel.check_stale(service.project.id)
    payload: dict[str, Any] = {
        "symbol_id": symbol_id,
        "symbol_found": symbol is not None,
        "symbol": symbol,
        "callers": [],
        "callees": [],
        "knowledge": [item.to_dict() for item in knowledge],
        "knowledge_count": knowledge_total,
        "knowledge_returned": len(knowledge),
        "stale_knowledge_count": stale_total,
        "knowledge_limit": knowledge_limit,
        "index": {
            "stale": changes["stale"],
            "changed_files": sum(
                len(value) for value in changes.values() if isinstance(value, list)
            ),
        },
    }
    if symbol is not None:
        payload["callers"] = service.intel.callers(
            service.project.id, symbol_id, limit=edge_limit
        )
        payload["callees"] = service.intel.callees(
            service.project.id, symbol_id, limit=edge_limit
        )
        payload["unresolved_references"] = service.intel.unresolved_references(
            service.project.id, symbol_id, sample_limit=0
        )["count"]
        payload["callee_summary"] = service.intel.outgoing_summary(
            service.project.id, symbol_id
        )
        payload["relations_out"] = service.intel.relations(
            service.project.id, symbol_id, "out", limit=edge_limit
        )
        payload["relations_in"] = service.intel.relations(
            service.project.id, symbol_id, "in", limit=edge_limit
        )
    return payload


def _reindex(
    service: Service,
    classpath: str | None,
    language: str,
    incremental: bool = True,
    source_roots: str | None = None,
) -> dict[str, Any]:
    compiled_classpath = [item for item in (classpath or "").split(os.pathsep) if item]
    compiled_roots = [
        item for item in (source_roots or "").split(os.pathsep) if item
    ]
    return reindex_project(
        service.db,
        service.project.id,
        service.project.root_path,
        language=language,
        classpath=compiled_classpath or None,
        source_roots=compiled_roots or None,
        incremental=incremental,
    )


# ── задачи: пошаговое исполнение агентом ────────────────────────────────

def _resolve_task_id(service: Service, task_id: str) -> str:
    if task_id:
        try:
            return service.repo.get_task(task_id, service.project.id).id
        except KeyError:
            raise KeyError(
                f"задача {task_id} не найдена в проекте {service.project.name}. "
                "Передайте project или запустите сессию из корня проекта"
            ) from None
    task = service.repo.latest_task(service.project.id)
    if task is None:
        raise KeyError("в проекте ещё нет задач")
    return task.id


def _resolve_step_id(service: Service, task_id: str, step_id: str) -> str:
    candidates = [step_id]
    if not step_id.startswith(f"{task_id}:"):
        candidates.insert(0, f"{task_id}:{step_id}")
    for candidate in candidates:
        try:
            step = service.repo.get_step(candidate)
        except KeyError:
            continue
        if step.task_id != task_id:
            raise PermissionError(
                f"шаг {step.id} принадлежит задаче {step.task_id}, а не {task_id}"
            )
        return step.id
    raise KeyError(f"шаг не найден: {step_id}")


def _task_list(service: Service, status: str, limit: int) -> dict[str, Any]:
    wanted = (status or "").strip().lower()
    valid = {item.value for item in TaskStatus}
    if wanted and wanted not in valid:
        raise ValueError(
            "status должен быть pending, running, done, failed или cancelled"
        )
    tasks = service.repo.list_tasks(service.project.id)
    if wanted:
        tasks = [task for task in tasks if task.status.value == wanted]
    tasks.sort(key=lambda task: (task.created_at, task.id), reverse=True)
    limit = min(max(limit, 1), MAX_LIMIT)
    shown = tasks[:limit]
    return {
        "count": len(shown),
        "total": len(tasks),
        "truncated": len(tasks) > len(shown),
        "tasks": [
            {
                "id": task.id,
                "goal": task.goal,
                "status": task.status.value,
                "acceptance": task.acceptance,
                "error": task.error,
                "created_at": task.created_at,
                "updated_at": task.updated_at,
            }
            for task in shown
        ],
    }


def _task_view(service: Service, task_id: str) -> dict[str, Any]:
    task = service.repo.get_task(task_id, service.project.id)
    steps = service.repo.get_steps(task.id)
    dependencies = service.repo.step_dependencies(task.id)
    ready = {step.id for step in service.repo.ready_steps(task.id)}
    events = service.repo.list_events(task.id)
    counts: dict[str, int] = {}
    for step in steps:
        counts[step.status.value] = counts.get(step.status.value, 0) + 1
    latest = service.repo.latest_result(task.id)
    open_steps = [step.id for step in steps if not step.status.terminal]
    terminal = task.status in (
        TaskStatus.DONE,
        TaskStatus.CANCELLED,
        TaskStatus.FAILED,
    )

    return {
        "task": {
            "id": task.id,
            "goal": task.goal,
            "acceptance": task.acceptance,
            "status": task.status.value,
            "error": task.error,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
        },
        "result": latest.to_dict() if latest is not None else None,
        "result_missing": terminal and latest is None,
        "acceptance_pending": bool(task.acceptance)
        and (latest is None or latest.acceptance_met is None),
        "results_total": service.repo.results_count(task.id),
        "open_steps": open_steps,
        "steps": [
            {
                "id": step.id,
                "title": step.title,
                "kind": step.kind,
                "status": step.status.value,
                "attempts": step.attempts,
                "max_attempts": step.max_attempts,
                "depends_on": dependencies.get(step.id, []),
                "ready": step.id in ready,
                "idempotency_key": step.idempotency_key,
                "input": step.input,
                "output": step.output,
                "error": step.error,
                "started_at": step.started_at,
                "finished_at": step.finished_at,
            }
            for step in steps
        ],
        "ready": [step.id for step in steps if step.id in ready],
        "counts": counts,
        "checkpoint": service.repo.latest_checkpoint(task.id),
        "events_total": len(events),
        "recent_events": [
            {
                "id": event.id,
                "type": event.type,
                "step_id": event.step_id,
                "payload": event.payload,
                "created_at": event.created_at,
            }
            for event in events[-10:]
        ],
    }


def _task_create(
    service: Service,
    goal: str,
    steps: list[dict[str, Any]],
    acceptance: str | None,
    max_attempts: int,
    max_total_steps: int,
) -> dict[str, Any]:
    if not goal.strip():
        raise ValueError("goal не может быть пустым")
    if not isinstance(steps, list):
        raise ValueError("steps должен быть массивом объектов")
    if any(not isinstance(step, dict) for step in steps):
        raise ValueError("каждый шаг должен быть объектом")
    for step in steps:
        attempt_limit = step.get("max_attempts")
        if attempt_limit is not None and (
            isinstance(attempt_limit, bool)
            or not isinstance(attempt_limit, int)
            or not 1 <= attempt_limit <= 100
        ):
            raise ValueError("max_attempts шага должен быть целым в диапазоне 1..100")
        if step.get("input") is not None and not isinstance(step["input"], dict):
            raise ValueError("input шага должен быть JSON-объектом")
        depends_on = step.get("depends_on") or []
        if not isinstance(depends_on, list) or any(
            not isinstance(dependency, str) for dependency in depends_on
        ):
            raise ValueError("depends_on шага должен быть массивом строк")
    if not 1 <= max_attempts <= 100:
        raise ValueError("max_attempts должен быть в диапазоне 1..100")
    if not 1 <= max_total_steps <= 1000:
        raise ValueError("max_total_steps должен быть в диапазоне 1..1000")
    if not 1 <= len(steps) <= min(max_total_steps, 200):
        raise ValueError("в плане должно быть от 1 до 200 шагов")

    plan = plan_from_dicts(steps)
    task = service.repo.create_task(
        service.project.id,
        goal,
        plan,
        acceptance=acceptance,
        max_attempts=max_attempts,
        max_total_steps=max_total_steps,
    )
    return _task_view(service, task.id)


def _task_step(
    service: Service,
    task_id: str,
    step_id: str,
    action: str,
    output: dict[str, Any] | None,
    error: str | None,
    reason: str | None,
) -> dict[str, Any]:
    if not task_id.strip():
        raise ValueError("для task_step нужен task_id")
    action = action.strip().lower()
    resolved_task = _resolve_task_id(service, task_id)
    resolved_step = _resolve_step_id(service, resolved_task, step_id)
    engine = Engine(service.db)

    if action == "start":
        engine.begin(resolved_task, resolved_step, project_id=service.project.id)
    elif action == "complete":
        if output is not None and not isinstance(output, dict):
            raise ValueError("output должен быть JSON-объектом")
        engine.complete(
            resolved_task,
            resolved_step,
            output or {},
            project_id=service.project.id,
        )
    elif action == "fail":
        if not error:
            raise ValueError("для action=fail нужен error")
        engine.fail(resolved_task, resolved_step, error, project_id=service.project.id)
    elif action == "skip":
        engine.skip(resolved_task, resolved_step, reason, project_id=service.project.id)
    else:
        raise ValueError("action должен быть start|complete|fail|skip")

    return _task_view(service, resolved_task)


def _task_recover(service: Service, task_id: str) -> dict[str, Any]:
    if not task_id.strip():
        raise ValueError("для task_recover нужен task_id")
    resolved = _resolve_task_id(service, task_id)
    Engine(service.db).recover(resolved, project_id=service.project.id)
    return _task_view(service, resolved)


def _task_cancel(service: Service, task_id: str, reason: str) -> dict[str, Any]:
    if not task_id.strip():
        raise ValueError("для task_cancel нужен task_id")
    resolved = _resolve_task_id(service, task_id)
    Engine(service.db).cancel(
        resolved,
        reason or "отменено агентом",
        project_id=service.project.id,
    )
    return _task_view(service, resolved)


def _task_complete(
    service: Service,
    task_id: str,
    summary: str,
    result: dict[str, Any] | None,
    acceptance_met: bool | None,
    acceptance_note: str,
) -> dict[str, Any]:
    if not summary.strip():
        raise ValueError("для task_complete нужен summary")
    resolved = _resolve_task_id(service, task_id or "")
    Engine(service.db).complete_task(
        resolved,
        summary,
        result,
        acceptance_met=acceptance_met,
        acceptance_note=acceptance_note or None,
        source="mcp",
        project_id=service.project.id,
    )
    return _task_view(service, resolved)


def _task_result(
    service: Service,
    task_id: str,
    history: bool,
    limit: int,
) -> dict[str, Any]:
    resolved = _resolve_task_id(service, task_id)
    task = service.repo.get_task(resolved, service.project.id)
    latest = service.repo.latest_result(resolved)
    payload = {
        "task_id": resolved,
        "status": task.status.value,
        "acceptance": task.acceptance,
        "result_missing": task.status in (
            TaskStatus.DONE,
            TaskStatus.CANCELLED,
            TaskStatus.FAILED,
        )
        and latest is None,
        "result": latest.to_dict() if latest is not None else None,
        "total": service.repo.results_count(resolved),
    }
    if history:
        payload["history"] = [
            item.to_dict()
            for item in service.repo.list_results(resolved, limit)
        ]
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aiplat.mcp_server", description="MCP-сервер aiplat (stdio)")
    parser.add_argument("--root", default=None, help="закрепить сервер за проектом")
    parser.add_argument("--db", default=None, help="путь к SQLite (по умолчанию <root>/.aiplat/state.db)")
    args = parser.parse_args(argv)

    if args.root:
        os.environ["AIPLAT_ROOT"] = str(Path(args.root).expanduser().resolve())
    if args.db:
        os.environ["AIPLAT_DB"] = str(Path(args.db).expanduser().resolve())

    pinned_root = os.environ.get("AIPLAT_ROOT")
    root = Path(pinned_root).expanduser() if pinned_root else Path.cwd()
    asyncio.run(apply_profile(server, root))

    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
