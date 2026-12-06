#!/usr/bin/env python3
"""A/B handoff: full context vs context pack в изолированных worktree.

Каждая задача: отдельный git worktree, отдельная aiplat DB, отдельная
OpenCode-сессия. Реальный проект не изменяется.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from aiplat import (
    CONFIRMED,
    ContextRepository,
    Database,
    Plan,
    SqliteMemory,
    StepSpec,
    TaskRepository,
    build_pack,
)

AIPLAT_ROOT = Path(__file__).resolve().parents[1]
PYTHON = AIPLAT_ROOT / ".venv" / "bin" / "python"
OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"
BASE = """
def add(a, b):
    return a - b


def slugify(text):
    return text.lower().replace(" ", "-")


def parse_date(value):
    return value


def merge_config(base, override):
    base.update(override)
    return base


def paginate(items, page, size):
    return items[(page - 1) * size:page * size]


def normalize_phone(value):
    return value


def sort_items(items):
    return items


def validate_email(value):
    return "@" in value


def cache_get(cache, key, now):
    return cache.get(key)


def format_bytes(number):
    return f"{number} B"
"""

DECISIONS = """# Decisions

- D-001: `add` — арифметическое сложение, не вычитание.
- D-002: `slugify` — транслитерация русского в латиницу, нижний регистр, пробелы в `-`.
- D-003: `parse_date` принимает ISO `YYYY-MM-DD` и `DD.MM.YYYY`, возвращает `date`.
- D-004: `merge_config` рекурсивно сливает словари и не мутирует `base`.
- D-005: `paginate` — страницы с 1, размер 1..100, номера вне диапазона зажимаются.
- D-006: `normalize_phone` приводит 10/11 цифр к `+7 (999) 123-45-67`.
- D-007: `sort_items` — priority по убыванию, затем name по возрастанию, стабильно.
- D-008: `validate_email` — ровно один `@`, точка в домене, без пробелов.
- D-009: `cache_get` — запись `(value, expires_at)`, истёкшая запись удаляется.
- D-010: `format_bytes` — двоичные единицы KiB/MiB/GiB, 1024.
"""

TESTS = {
    "task01": """from app.core import add


def test_add():
    assert add(2, 3) == 5
    assert add(-2, 1) == -1
""",
    "task02": """from app.core import slugify


def test_slugify():
    assert slugify("Привет Мир") == "privet-mir"
    assert slugify("Ёлка") == "elka"
""",
    "task03": """from datetime import date
from app.core import parse_date


def test_parse_date():
    assert parse_date("2026-12-06") == date(2026, 12, 6)
    assert parse_date("06.12.2026") == date(2026, 12, 6)
""",
    "task04": """from app.core import merge_config


def test_merge_config():
    base = {"a": {"b": 1}, "x": 1}
    merged = merge_config(base, {"a": {"c": 2}, "x": 2})
    assert merged == {"a": {"b": 1, "c": 2}, "x": 2}
    assert base == {"a": {"b": 1}, "x": 1}
""",
    "task05": """from app.core import paginate


def test_paginate():
    items = list(range(10))
    assert paginate(items, 1, 3) == [0, 1, 2]
    assert paginate(items, 0, 3) == [0, 1, 2]
    assert paginate(items, 99, 3) == [9]
    assert paginate(items, 1, 0) == [0]
""",
    "task06": """from app.core import normalize_phone


def test_normalize_phone():
    assert normalize_phone("89991234567") == "+7 (999) 123-45-67"
    assert normalize_phone("+7 999 123 45 67") == "+7 (999) 123-45-67"
""",
    "task07": """from app.core import sort_items


def test_sort_items():
    items = [
        {"name": "b", "priority": 1},
        {"name": "a", "priority": 1},
        {"name": "c", "priority": 2},
    ]
    assert [item["name"] for item in sort_items(items)] == ["c", "a", "b"]
""",
    "task08": """from app.core import validate_email


def test_validate_email():
    assert validate_email("a@b.ru")
    assert not validate_email("a b@c.ru")
    assert not validate_email("a@b")
    assert not validate_email("a@@b.ru")
""",
    "task09": """from app.core import cache_get


def test_cache_get():
    cache = {"x": (1, 0)}
    assert cache_get(cache, "x", 1) is None
    assert "x" not in cache
    cache = {"x": (1, 10)}
    assert cache_get(cache, "x", 2) == 1
""",
    "task10": """from app.core import format_bytes


def test_format_bytes():
    assert format_bytes(1024) == "1 KiB"
    assert format_bytes(1024 * 1024) == "1 MiB"
    assert format_bytes(1024 ** 3) == "1 GiB"
""",
}

TASKS = [
    {"id": "task01", "decision": "D-001", "goal": "Исправить add: сложение, не вычитание"},
    {"id": "task02", "decision": "D-002", "goal": "Реализовать slugify с транслитерацией русского"},
    {"id": "task03", "decision": "D-003", "goal": "Реализовать parse_date для ISO и DD.MM.YYYY"},
    {"id": "task04", "decision": "D-004", "goal": "Реализовать рекурсивный merge_config без мутации"},
    {"id": "task05", "decision": "D-005", "goal": "Реализовать paginate с 1-based и clamp"},
    {"id": "task06", "decision": "D-006", "goal": "Реализовать normalize_phone в формат +7"},
    {"id": "task07", "decision": "D-007", "goal": "Реализовать стабильную сортировку sort_items"},
    {"id": "task08", "decision": "D-008", "goal": "Усилить validate_email"},
    {"id": "task09", "decision": "D-009", "goal": "Реализовать TTL cache_get"},
    {"id": "task10", "decision": "D-010", "goal": "Реализовать format_bytes в KiB/MiB/GiB"},
]


def cleanup_opencode_dirs(root: Path) -> None:
    """Удаляет project/worktree записи OpenCode для временного каталога.

    Иначе `POST /api/location/reload` падает на уже удалённых worktree.
    """
    prefix = str(root.resolve())
    try:
        con = sqlite3.connect(OPENCODE_DB, timeout=10)
        con.execute("pragma busy_timeout=5000")
        with con:
            con.execute(
                "delete from worktree where directory like ?", (prefix + "%",)
            )
            con.execute(
                "delete from project_directory where directory like ?", (prefix + "%",)
            )
            con.execute("delete from project where worktree like ?", (prefix + "%",))
        con.close()
    except Exception as error:  # noqa: BLE001 - очистка не должна ронять прогон
        print(f"cleanup opencode dirs: {error}", file=sys.stderr)


def sh(cmd, *, cwd=None, timeout=600, env=None):
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def prepare_base(root: Path) -> Path:
    base = root / "base"
    (base / "app").mkdir(parents=True)
    (base / "tests").mkdir()
    (base / "docs").mkdir()
    (base / "app" / "__init__.py").write_text("", encoding="utf-8")
    (base / "app" / "core.py").write_text(BASE, encoding="utf-8")
    (base / "docs" / "DECISIONS.md").write_text(DECISIONS, encoding="utf-8")
    for name, text in TESTS.items():
        (base / "tests" / f"test_{name}.py").write_text(text, encoding="utf-8")
    sh(["git", "init", "-q"], cwd=base)
    sh(["git", "add", "-A"], cwd=base)
    sh(
        [
            "git",
            "-c",
            "user.email=ab@example.invalid",
            "-c",
            "user.name=AB",
            "commit",
            "-qm",
            "base",
        ],
        cwd=base,
    )
    return base


def seed_aiplat(root: Path, task: dict) -> tuple[Database, str, str]:
    db = Database(root / ".aiplat" / "state.db")
    repo = TaskRepository(db)
    project = repo.create_project(root.name, str(root))
    created = repo.create_task(
        project.id,
        task["goal"],
        Plan((StepSpec(id="work", title="Реализовать"),)),
        acceptance=f".venv/bin/python -m pytest tests/test_{task['id']}.py -q",
    )
    memory = SqliteMemory(db)
    memory.add(
        project.id,
        f"{task['decision']}: {task['goal']}",
        kind="decision",
        status=CONFIRMED,
        source_ref=f"docs/DECISIONS.md#{task['decision'].lower()}",
        meta={"decision_id": task["decision"]},
    )
    ContextRepository(db).add_item(
        project.id,
        "file",
        "app/core.py",
        session_id="seed",
        summary="seed",
    )
    return db, project.id, created.id


def render_pack(pack: dict) -> str:
    lines = ["aiplat context pack"]
    task = (pack.get("must") or {}).get("task")
    if task:
        lines.append(f"задача: {task['id']} {task['goal']}")
        if task.get("acceptance"):
            lines.append(f"приёмка: {task['acceptance']}")
    for decision in (pack.get("decisions") or [])[:5]:
        lines.append(f"решение {decision.get('decision_id')}: {decision.get('statement')}")
    for file in (pack.get("files") or [])[:5]:
        lines.append(f"файл {file.get('path')}")
    for gap in (pack.get("gaps") or [])[:5]:
        lines.append(f"gap: {gap}")
    lines.append("код не пересказывать: читать с диска")
    return "\n".join(lines)


def api(method: str, path: str, data=None) -> dict:
    cmd = ["opencode", "api", method, path]
    if data is not None:
        cmd += ["--data", json.dumps(data, ensure_ascii=False)]
    cp = sh(cmd, timeout=60)
    if cp.returncode != 0:
        raise RuntimeError(f"api {method} {path}: {cp.stderr[-800:]}")
    text = cp.stdout.strip()
    return json.loads(text) if text else {}


def session_tokens(session_id: str) -> dict:
    con = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    row = con.execute(
        "select tokens_input,tokens_output,tokens_reasoning,tokens_cache_read,"
        "tokens_cache_write from session_v2 where id=?",
        (session_id,),
    ).fetchone()
    count = con.execute(
        "select count(*) from session_message where session_id=? and type='assistant'",
        (session_id,),
    ).fetchone()[0]
    con.close()
    if row is None:
        return {}
    return {
        "input": row["tokens_input"] or 0,
        "output": row["tokens_output"] or 0,
        "reasoning": row["tokens_reasoning"] or 0,
        "cache_read": row["tokens_cache_read"] or 0,
        "cache_write": row["tokens_cache_write"] or 0,
        "assistant_messages": count,
    }


def _assert_isolated(run_dir: Path, root: Path) -> None:
    """Прогон обязан жить внутри временного root, а не в реальном проекте."""
    resolved = run_dir.resolve()
    root_resolved = root.resolve()
    if root_resolved not in resolved.parents:
        raise RuntimeError(f"worktree вне temp root: {resolved} не внутри {root_resolved}")
    if resolved == AIPLAT_ROOT.resolve():
        raise RuntimeError("worktree совпал с реальным проектом")


def run_one(base: Path, task: dict, condition: str, root: Path) -> dict:
    run_dir = root / f"{task['id']}-{condition}"
    _assert_isolated(run_dir, root)
    sh(["git", "worktree", "add", "--detach", str(run_dir), "HEAD"], cwd=base)
    (run_dir / ".venv").symlink_to(AIPLAT_ROOT / ".venv")
    db, project_id, task_id = seed_aiplat(run_dir, task)
    pack_tokens = 0
    if condition == "pack":
        pack = build_pack(db, project_id, task_id=task_id, budget_tokens=4000)
        pack_text = render_pack(pack)
        pack_tokens = pack["budget"]["estimated_tokens"]
    db.close()

    session = api(
        "post",
        "/api/session",
        {
            "title": f"AB {task['id']} {condition}",
            "location": {"directory": str(run_dir.resolve())},
            "agent": "build",
        },
    )["data"]
    session_id = session["id"]
    if condition == "pack":
        api(
            "put",
            f"/api/experimental/session/{session_id}/instructions/entries/aiplat-pack",
            {"value": pack_text},
        )

    prompt = (
        f"Реализуй задачу: {task['goal']}. "
        f"Проверь: .venv/bin/python -m pytest tests/test_{task['id']}.py -q. "
        "Следуй docs/DECISIONS.md. Не меняй тесты. Не задавай вопросов. "
        "Если есть aiplat-pack — используй его как handoff."
    )
    started = time.time()
    run = sh(
        [
            "opencode",
            "run",
            "--session",
            session_id,
            "--auto",
            "--model",
            "opencode-go/deepseek-v4.1-flash",
            "--agent",
            "build",
            "--format",
            "json",
            prompt,
        ],
        cwd=run_dir,
        timeout=600,
    )
    elapsed = round(time.time() - started, 1)
    acceptance = sh(
        [str(run_dir / ".venv" / "bin" / "python"), "-m", "pytest", f"tests/test_{task['id']}.py", "-q"],
        cwd=run_dir,
        timeout=120,
    )
    tokens = session_tokens(session_id)
    result = {
        "task": task["id"],
        "condition": condition,
        "accepted": acceptance.returncode == 0,
        "acceptance_tail": acceptance.stdout[-500:],
        "run_returncode": run.returncode,
        "run_tail": (run.stderr or run.stdout)[-500:],
        "seconds": elapsed,
        "tokens": tokens,
        "pack_tokens": pack_tokens,
    }
    try:
        api("delete", f"/api/session/{session_id}")
    except Exception:
        pass
    sh(["git", "worktree", "remove", "--force", str(run_dir)], cwd=base)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument(
        "--tasks",
        help="список id через запятую, например task07,task02,task05",
    )
    parser.add_argument(
        "--order",
        choices=["auto", "reversed"],
        default="auto",
        help="auto — чередовать по индексу; reversed — всегда pack первым",
    )
    parser.add_argument("--out", default=str(AIPLAT_ROOT / "docs/analysis/handoff-ab-results.json"))
    args = parser.parse_args()

    selected = TASKS[: args.limit]
    if args.tasks:
        wanted = {name.strip() for name in args.tasks.split(",") if name.strip()}
        selected = [task for task in TASKS if task["id"] in wanted]
        missing = wanted - {task["id"] for task in selected}
        if missing:
            raise SystemExit(f"неизвестные задачи: {sorted(missing)}")

    root = Path(tempfile.mkdtemp(prefix="handoff-ab-"))
    out_path = Path(args.out)
    results = []

    def flush() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps({"tasks": results}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    try:
        base = prepare_base(root)
        for index, task in enumerate(selected):
            conditions = ["baseline", "pack"]
            if args.order == "reversed" or (args.order == "auto" and index % 2):
                conditions.reverse()
            for condition in conditions:
                print(f"RUN {task['id']} {condition}", flush=True)
                results.append(run_one(base, task, condition, root))
                flush()
        for item in results:
            t = item["tokens"]
            print(
                f"{item['task']:8} {item['condition']:8} accepted={item['accepted']!s:5} "
                f"sec={item['seconds']:6.1f} input={t.get('input',0):8} "
                f"cache={t.get('cache_read',0):10} out={t.get('output',0):6} "
                f"reason={t.get('reasoning',0):6} pack={item['pack_tokens']}"
            )
    finally:
        cleanup_opencode_dirs(root)
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
