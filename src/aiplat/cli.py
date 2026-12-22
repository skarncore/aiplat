"""Минимальный CLI: индекс, запросы к графу, память, демо-задача."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .codeintel import (
    AdapterUnavailable,
    CodeIntel,
    build_adapter,
    detect_language,
    reindex_project,
)
from .codeintel.lock import index_lock
from .context import ContextRepository, build_pack
from .memory import CONFIRMED, HYPOTHESIS, SqliteMemory
from .models import Plan, StepSpec, TaskStatus
from .orchestrator import Engine, StepContext
from .storage import Database
from .tasks import TaskRepository


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _context(args) -> tuple[Database, TaskRepository, Any]:
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"каталог не найден: {root}")

    db_path = Path(args.db).expanduser() if args.db else root / ".aiplat" / "state.db"
    db = Database(db_path)
    repo = TaskRepository(db)
    project = repo.get_project_by_root(str(root))
    if project is None:
        project = repo.create_project(root.name, str(root))
    return db, repo, project


def cmd_index(args) -> int:
    db, _, project = _context(args)

    if args.check:
        language = args.language
        if language == "auto":
            language = detect_language(project.root_path)
        try:
            adapter = build_adapter(language)
        except AdapterUnavailable as error:
            print(f"адаптер недоступен: {error}", file=sys.stderr)
            return 2
        _print(adapter.check())
        return 0

    try:
        with index_lock(db.path):
            payload = reindex_project(
                db,
                project.id,
                project.root_path,
                language=args.language,
                source_roots=args.source or None,
                classpath=args.classpath or None,
                incremental=not args.full,
            )
    except AdapterUnavailable as error:
        print(f"адаптер недоступен: {error}", file=sys.stderr)
        return 2

    _print(payload)
    return 0


def cmd_status(args) -> int:
    db, _, project = _context(args)
    intel = CodeIntel(db)
    changes = intel.check_stale(project.id)
    index = intel.status(project.id)
    _print(
        {
            "index": index,
            "stale": changes,
            "coverage": _coverage(index, changes),
            "missing_files": sum(
                len(items) for items in changes.values() if isinstance(items, list)
            ),
        }
    )
    return 0


def _coverage(index: dict, changes: dict) -> float | None:
    if index.get("mode") == "docs":
        return None
    files = int(index.get("files") or 0)
    if files == 0:
        return 0.0
    added = len(changes.get("added", []))
    return round(files / max(1, files + added), 3)


def cmd_brief(args) -> int:
    """Компактная карточка проекта для OpenCode-плагина."""
    db, repo, project = _context(args)
    intel = CodeIntel(db)
    changes = intel.check_stale(project.id)
    index = intel.status(project.id)

    tasks = repo.list_tasks(project.id)
    counts: dict[str, int] = {}
    active: list[dict] = []
    for task in tasks:
        status = task.status.value
        counts[status] = counts.get(status, 0) + 1
        if status in ("running", "pending"):
            active.append(
                {
                    "id": task.id,
                    "goal": task.goal[:160],
                    "status": status,
                    "updated_at": task.updated_at,
                }
            )
    active.sort(key=lambda item: item["updated_at"], reverse=True)
    missing_results = sum(
        1
        for task in tasks
        if task.status in (TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.CANCELLED)
        and repo.latest_result(task.id) is None
    )
    now = datetime.now(timezone.utc)
    old_pending = 0
    for task in tasks:
        if task.status is not TaskStatus.PENDING:
            continue
        try:
            updated = datetime.fromisoformat(task.updated_at)
        except ValueError:
            continue
        if now - updated > timedelta(days=14):
            old_pending += 1
    calls = int(index.get("calls") or 0)
    external = int(index.get("external_calls") or 0)
    unresolved = int(index.get("unresolved_calls") or 0)
    resolution_rate = round(1 - unresolved / calls, 3) if calls else None
    internal_calls = calls - external
    internal_resolution_rate = (
        round((calls - unresolved) / internal_calls, 3)
        if internal_calls > 0
        else None
    )

    decisions = SqliteMemory(db).search(
        project.id,
        kinds=["decision"],
        statuses=[CONFIRMED],
        limit=5,
    )
    payload = {
        "project": {
            "id": project.id,
            "name": project.name,
            "root": project.root_path,
        },
        "index": {
            "indexed": bool(index.get("indexed")),
            "mode": index.get("mode", "code"),
            "applicable": index.get("applicable", True),
            "language": index.get("language"),
            "files": index.get("files", 0),
            "symbols": index.get("symbols", 0),
            "stale": bool(index.get("stale")),
            "coverage": _coverage(index, changes),
            "resolution_rate": resolution_rate,
            "internal_resolution_rate": internal_resolution_rate,
        },
        "tasks": {
            "counts": counts,
            "missing_results": missing_results,
            "old_pending": old_pending,
            "active": active[:3],
        },
        "decisions": [
            {
                "id": item.id,
                "statement": item.statement[:160],
                "source_ref": item.source_ref,
            }
            for item in decisions
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_find(args) -> int:
    db, _, project = _context(args)
    _print(CodeIntel(db).find_symbol(project.id, args.name, kind=args.kind, limit=args.limit))
    return 0


def cmd_callers(args) -> int:
    db, _, project = _context(args)
    _print(CodeIntel(db).callers(project.id, args.symbol, limit=args.limit))
    return 0


def cmd_callees(args) -> int:
    db, _, project = _context(args)
    _print(CodeIntel(db).callees(project.id, args.symbol, limit=args.limit))
    return 0


def cmd_trace(args) -> int:
    db, _, project = _context(args)
    _print(
        CodeIntel(db).trace(
            project.id,
            args.symbol,
            direction=args.direction,
            depth=args.depth,
            limit=args.limit,
        )
    )
    return 0


def cmd_deps(args) -> int:
    db, _, project = _context(args)
    _print(CodeIntel(db).dependencies(project.id, file_path=args.file, module=args.module))
    return 0


def cmd_memory(args) -> int:
    db, _, project = _context(args)
    memory = SqliteMemory(db)
    action = args.action

    if action == "add":
        if not args.statement:
            print('нужно утверждение: aiplat memory add "..."', file=sys.stderr)
            return 2
        symbol = (args.symbol or "").strip() or None
        if symbol and CodeIntel(db).get_symbol(project.id, symbol) is None:
            print(f"символ не найден: {symbol}", file=sys.stderr)
            return 2
        meta = {}
        if args.meta:
            meta = json.loads(args.meta)
            if not isinstance(meta, dict):
                print("--meta должен быть JSON-объектом", file=sys.stderr)
                return 2
        if args.decision_id:
            meta["decision_id"] = args.decision_id
        item = memory.add(
            project.id,
            args.statement,
            kind=args.kind or "fact",
            status=CONFIRMED if args.confirmed else HYPOTHESIS,
            source_type=args.source,
            source_ref=args.ref,
            confidence=args.confidence,
            meta=meta or None,
            symbol_id=symbol,
        )
        _print(item.to_dict())
        return 0

    if action == "search":
        _print(
            [
                item.to_dict()
                for item in memory.search(
                    project.id,
                    args.query,
                    symbol_id=(args.symbol or "").strip() or None,
                    limit=args.limit,
                    include_stale=args.include_stale,
                )
            ]
        )
        return 0

    if action == "get":
        knowledge_id = (args.id or args.statement or "").strip()
        if not knowledge_id:
            print("нужен id: aiplat memory get <id>", file=sys.stderr)
            return 2
        _print(memory.get(project.id, knowledge_id).to_dict())
        return 0

    if action == "list":
        status = (args.status or "").strip()
        items = memory.search(
            project.id,
            None,
            kinds=[args.kind] if args.kind else None,
            statuses=[status] if status else None,
            decision_id=(args.decision_id or "").strip() or None,
            source_ref=(args.source_ref or "").strip() or None,
            limit=args.limit,
            include_stale=args.include_stale or status == "stale",
        )
        _print({"count": len(items), "items": [item.to_dict() for item in items]})
        return 0

    if action == "supersede":
        old_id = (args.id or args.statement or "").strip()
        text = (args.text or "").strip()
        if not old_id or not text:
            print(
                "нужно: aiplat memory supersede <id> --text \"...\"",
                file=sys.stderr,
            )
            return 2
        old = memory.get(project.id, old_id)
        meta = dict(old.meta)
        meta["supersedes"] = old.id
        if args.reason:
            meta["supersede_reason"] = args.reason
        if args.decision_id:
            meta["decision_id"] = args.decision_id
        status = CONFIRMED if old.status == CONFIRMED else HYPOTHESIS
        if args.confirmed:
            status = CONFIRMED
        replacement = memory.supersede(
            project.id,
            old.id,
            text,
            kind=args.kind or old.kind,
            status=status,
            source_type=args.source,
            source_ref=args.ref if args.ref is not None else old.source_ref,
            meta=meta,
        )
        payload = replacement.to_dict()
        payload["superseded"] = old.id
        _print(payload)
        return 0

    if action == "stale":
        knowledge_id = (args.id or args.statement or "").strip()
        if not knowledge_id:
            print("нужен id: aiplat memory stale <id>", file=sys.stderr)
            return 2
        updated = memory.mark_stale(
            project.id,
            knowledge_id,
            superseded_by=(args.superseded_by or "").strip() or None,
            reason=args.reason,
        )
        payload = updated.to_dict()
        payload["marked_stale"] = True
        _print(payload)
        return 0

    print(f"неизвестное действие: {action}", file=sys.stderr)
    return 2


def _task_for_cli(repo, project, task_id: str):
    task = repo.get_task(task_id, project.id) if task_id else repo.latest_task(project.id)
    if task is None:
        raise KeyError("в проекте ещё нет задач")
    return task


def cmd_task_complete(args) -> int:
    db, repo, project = _context(args)
    task = _task_for_cli(repo, project, args.task_id)
    result = None
    if args.result:
        payload = json.loads(Path(args.result).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            print("результат должен быть JSON-объектом", file=sys.stderr)
            return 2
        result = payload
    acceptance = {"yes": True, "no": False, "unknown": None}[args.acceptance]
    Engine(db).complete_task(
        task.id,
        args.summary,
        result,
        acceptance_met=acceptance,
        acceptance_note=args.note or None,
        source="cli",
        project_id=project.id,
    )
    updated = repo.get_task(task.id, project.id)
    _print(
        {
            "task": {
                "id": updated.id,
                "goal": updated.goal,
                "status": updated.status.value,
            },
            "result": repo.latest_result(task.id).to_dict(),
        }
    )
    return 0


def cmd_task_result(args) -> int:
    db, repo, project = _context(args)
    task = _task_for_cli(repo, project, args.task_id)
    latest = repo.latest_result(task.id)
    payload = {
        "task_id": task.id,
        "status": task.status.value,
        "acceptance": task.acceptance,
        "result": latest.to_dict() if latest is not None else None,
        "total": repo.results_count(task.id),
    }
    if args.history:
        payload["history"] = [item.to_dict() for item in repo.list_results(task.id, args.limit)]
    _print(payload)
    return 0


def cmd_task_backfill(args) -> int:
    db, repo, project = _context(args)
    candidates = [
        task
        for task in repo.list_tasks(project.id)
        if task.status in (TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.CANCELLED)
        and repo.latest_result(task.id) is None
    ]
    if args.dry_run:
        _print({"tasks": [task.id for task in candidates], "count": len(candidates)})
        return 0
    for task in candidates:
        steps = repo.get_steps(task.id)
        Engine(db).record_result(
            task.id,
            "Результат не фиксировался; восстановлено из шагов задачи",
            {
                "steps": [
                    {
                        "title": step.title,
                        "status": step.status.value,
                        "output": step.output,
                    }
                    for step in steps
                ]
            },
            acceptance_met=None,
            acceptance_note="backfill",
            author="engine",
            source="backfill",
            project_id=project.id,
        )
    _print({"backfilled": len(candidates)})
    return 0


def cmd_context_note(args) -> int:
    db, _, project = _context(args)
    item = ContextRepository(db).add_item(
        project.id,
        args.kind,
        args.ref,
        session_id=args.session,
        summary=args.summary,
        hash=args.hash,
    )
    _print(item.to_dict())
    return 0


def cmd_context_checkpoint(args) -> int:
    db, _, project = _context(args)
    state = {}
    if args.state:
        state = json.loads(args.state)
        if not isinstance(state, dict):
            print("--state должен быть JSON-объектом", file=sys.stderr)
            return 2
    checkpoint = ContextRepository(db).add_checkpoint(
        project.id,
        session_id=args.session,
        task_id=args.task or None,
        summary=args.summary,
        state=state,
        token_estimate=args.tokens,
        source="cli",
    )
    _print(checkpoint.to_dict())
    return 0


def cmd_context_pack(args) -> int:
    db, _, project = _context(args)
    pack = build_pack(
        db,
        project.id,
        session_id=args.session,
        task_id=args.task or None,
        query=args.query,
        files=args.file or None,
        symbols=args.symbol or None,
        budget_tokens=args.budget,
        latest_task=args.latest_task,
    )
    _print(pack)
    return 0


def cmd_demo(args) -> int:
    """Показывает полный цикл: план, выполнение, чекпоинт, события."""
    db, repo, project = _context(args)
    workdir = Path(project.root_path) / ".aiplat" / "demo"
    workdir.mkdir(parents=True, exist_ok=True)

    def plan_step(context: StepContext):
        target = workdir / "plan.json"
        target.write_text(json.dumps({"goal": context.task.goal}, ensure_ascii=False), encoding="utf-8")
        context.artifact(target)
        return {"plan": str(target)}

    def implement_step(context: StepContext):
        target = workdir / "impl.txt"
        target.write_text("реализация\n", encoding="utf-8")
        context.artifact(target)
        return {"file": str(target)}

    def verify_step(context: StepContext):
        target = workdir / "impl.txt"
        if not target.is_file():
            raise RuntimeError("нет артефакта реализации")
        return {"verified": True}

    plan = Plan(
        (
            StepSpec("plan", "Plan", kind="plan"),
            StepSpec("implement", "Implement", kind="implement", depends_on=("plan",)),
            StepSpec("verify", "Verify", kind="verify", depends_on=("implement",)),
        )
    )
    task = repo.create_task(project.id, args.goal, plan)
    engine = Engine(db, {"plan": plan_step, "implement": implement_step, "verify": verify_step})
    result = engine.run(task.id)

    _print(
        {
            "task": task.id,
            "status": result.status.value,
            "artifacts": [artifact.path for artifact in repo.list_artifacts(task.id)],
            "events": [event.type for event in repo.list_events(task.id)],
            "status_detail": engine.status(task.id),
        }
    )
    return 0 if result.status.value == "done" else 1


def cmd_opencode_install(args) -> int:
    """Установить интеграцию OpenCode из пакета (wheel или исходники)."""
    from .opencode_setup import install_opencode

    try:
        result = install_opencode(
            config_dir=args.config_dir,
            projects_dir=args.projects_dir,
        )
    except (OSError, ValueError) as error:
        print(f"ошибка установки OpenCode: {error}", file=sys.stderr)
        return 1
    _print(result)
    return 0


def package_version() -> str:
    """Версия установленного дистрибутива aiplat-core."""
    try:
        from importlib.metadata import version

        return version("aiplat-core")
    except Exception:
        return "0.0.0"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aiplat", description="Локальная AI-платформа")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {package_version()}"
    )
    parser.add_argument("--root", default=".", help="корень проекта (по умолчанию текущий каталог)")
    parser.add_argument("--db", default=None, help="путь к SQLite (по умолчанию <root>/.aiplat/state.db)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    index = subparsers.add_parser("index", help="проиндексировать проект")
    index.add_argument(
        "--language",
        choices=["auto", "cpp", "java", "kotlin", "python", "typescript", "polyglot"],
        default="auto",
        help="языковой адаптер (по умолчанию автоопределение)",
    )
    index.add_argument("--source", action="append", help="каталог исходников (можно повторять)")
    index.add_argument("--classpath", action="append", help="элемент classpath (можно повторять)")
    index.add_argument("--full", action="store_true", help="принудительная полная переиндексация")
    index.add_argument("--check", action="store_true", help="только проверить готовность адаптера")
    index.set_defaults(func=cmd_index)

    status = subparsers.add_parser("status", help="состояние индекса")
    status.set_defaults(func=cmd_status)

    brief = subparsers.add_parser("brief", help="компактная карточка проекта (JSON)")
    brief.set_defaults(func=cmd_brief)

    find = subparsers.add_parser("find", help="найти символ")
    find.add_argument("name")
    find.add_argument("--kind", default=None)
    find.add_argument("--limit", type=int, default=20)
    find.set_defaults(func=cmd_find)

    callers = subparsers.add_parser("callers", help="кто вызывает символ")
    callers.add_argument("symbol")
    callers.add_argument("--limit", type=int, default=50)
    callers.set_defaults(func=cmd_callers)

    callees = subparsers.add_parser("callees", help="кого вызывает символ")
    callees.add_argument("symbol")
    callees.add_argument("--limit", type=int, default=50)
    callees.set_defaults(func=cmd_callees)

    trace = subparsers.add_parser("trace", help="цепочка вызовов")
    trace.add_argument("symbol")
    trace.add_argument("--direction", choices=["callees", "callers"], default="callees")
    trace.add_argument("--depth", type=int, default=3)
    trace.add_argument("--limit", type=int, default=100)
    trace.set_defaults(func=cmd_trace)

    deps = subparsers.add_parser("deps", help="зависимости файла или модуля")
    deps.add_argument("--file", default=None)
    deps.add_argument("--module", default=None)
    deps.set_defaults(func=cmd_deps)

    memory = subparsers.add_parser("memory", help="долговременные знания")
    memory.add_argument(
        "action",
        choices=["add", "search", "get", "list", "supersede", "stale"],
    )
    memory.add_argument("statement", nargs="?", default=None)
    memory.add_argument("--id", default=None, help="id знания для get/supersede/stale")
    memory.add_argument("--text", default=None, help="новая формулировка для supersede")
    memory.add_argument("--reason", default=None, help="причина stale/supersede")
    memory.add_argument("--superseded-by", default=None)
    memory.add_argument("--query", default=None)
    memory.add_argument("--kind", default=None)
    memory.add_argument("--status", default=None)
    memory.add_argument("--decision-id", default=None)
    memory.add_argument("--source-ref", default=None, help="фильтр для list")
    memory.add_argument("--meta", default=None, help="JSON-объект метаданных")
    memory.add_argument("--confirmed", action="store_true")
    memory.add_argument("--source", default="human")
    memory.add_argument("--ref", default=None)
    memory.add_argument("--confidence", type=float, default=None)
    memory.add_argument("--limit", type=int, default=10)
    memory.add_argument("--symbol", default=None, help="symbol_id для связи знания")
    memory.add_argument("--include-stale", action="store_true", help="включить устаревшие")
    memory.set_defaults(func=cmd_memory)

    task = subparsers.add_parser("task", help="результаты задач")
    task_sub = task.add_subparsers(dest="task_command", required=True)

    complete = task_sub.add_parser("complete", help="зафиксировать результат")
    complete.add_argument("task_id", nargs="?", default="")
    complete.add_argument("--summary", required=True)
    complete.add_argument("--result", default=None, help="JSON-файл с результатом")
    complete.add_argument(
        "--acceptance",
        choices=["yes", "no", "unknown"],
        default="unknown",
    )
    complete.add_argument("--note", default="")
    complete.set_defaults(func=cmd_task_complete)

    result = task_sub.add_parser("result", help="показать результат")
    result.add_argument("task_id", nargs="?", default="")
    result.add_argument("--history", action="store_true")
    result.add_argument("--limit", type=int, default=10)
    result.set_defaults(func=cmd_task_result)

    backfill = task_sub.add_parser(
        "backfill-results",
        help="восстановить результаты терминальных задач из шагов",
    )
    backfill.add_argument("--dry-run", action="store_true")
    backfill.set_defaults(func=cmd_task_backfill)

    context = subparsers.add_parser("context", help="context pack и session journal")
    context_sub = context.add_subparsers(dest="context_command", required=True)

    note = context_sub.add_parser("note", help="записать элемент session journal")
    note.add_argument("--session", default=None)
    note.add_argument(
        "--kind",
        required=True,
        choices=["file", "symbol", "decision", "question", "command", "test", "note"],
    )
    note.add_argument("--ref", required=True)
    note.add_argument("--summary", default=None)
    note.add_argument("--hash", default=None)
    note.set_defaults(func=cmd_context_note)

    checkpoint = context_sub.add_parser("checkpoint", help="сохранить handoff")
    checkpoint.add_argument("--session", default=None)
    checkpoint.add_argument("--task", default=None)
    checkpoint.add_argument("--summary", default="")
    checkpoint.add_argument("--state", default=None, help="JSON-объект состояния")
    checkpoint.add_argument("--tokens", type=int, default=None)
    checkpoint.set_defaults(func=cmd_context_checkpoint)

    pack = context_sub.add_parser("pack", help="собрать контекстный пакет")
    pack.add_argument("--session", default=None)
    pack.add_argument("--task", default=None)
    pack.add_argument("--query", default="")
    pack.add_argument("--file", action="append", default=None)
    pack.add_argument("--symbol", action="append", default=None)
    pack.add_argument("--budget", type=int, default=4000)
    pack.add_argument("--latest-task", action="store_true", help="взять последнюю задачу проекта")
    pack.set_defaults(func=cmd_context_pack)

    demo = subparsers.add_parser("demo", help="демо-задача с чекпоинтами")
    demo.add_argument("--goal", default="Демонстрационная задача")
    demo.set_defaults(func=cmd_demo)

    opencode = subparsers.add_parser("opencode", help="интеграция с OpenCode")
    opencode_sub = opencode.add_subparsers(dest="opencode_command", required=True)
    opencode_install = opencode_sub.add_parser(
        "install",
        help="установить конфиг, правила, агентов и плагин OpenCode",
    )
    opencode_install.add_argument(
        "--config-dir",
        default=None,
        help="каталог настроек OpenCode (по умолчанию ~/.config/opencode)",
    )
    opencode_install.add_argument(
        "--projects-dir",
        default=None,
        help="папка проектов для permissions (по умолчанию ~/projects)",
    )
    opencode_install.set_defaults(func=cmd_opencode_install)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyError as error:
        print(f"не найдено: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
