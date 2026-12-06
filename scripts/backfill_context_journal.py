#!/usr/bin/env python3
"""Восстанавливает context journal из истории OpenCode-сессии.

Нужно для сессий, созданных до установки плагина: у них `context_items`
пуст, хотя инструменты читали и меняли файлы.

По умолчанию dry-run. С `--apply` пишет в `.aiplat/state.db` и делает бэкап.

Источник: `~/.local/share/opencode/opencode.db`, таблица `session_part`,
тип `tool`; пути берутся из `state.input.{filePath,path,file}`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from aiplat import ContextRepository, Database, TaskRepository

OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"

# какие инструменты дают какой kind
READ_TOOLS = {"read", "grep", "glob"}
WRITE_TOOLS = {"edit", "write"}

SKIP_PARTS = {
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".DS_Store",
}
SKIP_SUFFIXES = {".apk", ".aab", ".so", ".dylib", ".dll", ".pyc", ".png", ".jpg", ".jpeg", ".webp", ".gif"}


def normalize(root: Path, raw: str) -> str | None:
    if not raw:
        return None
    raw = raw.strip().strip('"').strip("'")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    parts = rel.parts
    if any(part in SKIP_PARTS for part in parts):
        return None
    if rel.suffix.lower() in SKIP_SUFFIXES:
        return None
    if not path.is_file():
        return None
    return rel.as_posix()


def extract(session: str, root: Path, db_path: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select data, time_created from session_part "
        "where session_id=? and type='tool' order by time_created",
        (session,),
    ).fetchall()
    con.close()

    found: dict[tuple[str, str], dict] = {}
    for row in rows:
        try:
            data = json.loads(row["data"])
        except Exception:
            continue
        name = str(data.get("name") or "")
        if name not in READ_TOOLS | WRITE_TOOLS:
            continue
        state = data.get("state") or {}
        if state.get("status") != "completed":
            continue
        inp = state.get("input") or {}
        raw = inp.get("filePath") or inp.get("path") or inp.get("file")
        if not isinstance(raw, str):
            continue
        rel = normalize(root, raw)
        if not rel:
            continue
        kind = "file"
        found[(kind, rel)] = {
            "kind": kind,
            "ref": rel,
            "summary": name,
            "time": row["time_created"],
        }
    return sorted(found.values(), key=lambda item: item["time"])


def existing(session: str, root: Path) -> set[tuple[str, str]]:
    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).get_project_by_root(root)
        if project is None:
            return set()
        rows = db.conn.execute(
            "select kind, ref from context_items where project_id=? and session_id=?",
            (project.id, session),
        ).fetchall()
        return {(row["kind"], row["ref"]) for row in rows}
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="корень проекта")
    parser.add_argument("--session", required=True, help="id OpenCode-сессии")
    parser.add_argument("--opencode-db", default=str(OPENCODE_DB))
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--apply", action="store_true", help="записать в state.db")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    items = extract(args.session, root, Path(args.opencode_db))[: args.limit]
    have = existing(args.session, root) if args.apply else set()
    todo = [item for item in items if (item["kind"], item["ref"]) not in have]

    counts: dict[str, int] = {}
    for item in items:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    print(f"root: {root}")
    print(f"session: {args.session}")
    print(f"найдено ссылок: {len(items)} {counts}")
    print(f"уже в journal: {len(have)}; к добавлению: {len(todo)}")
    for item in todo[:15]:
        print(f"  {item['kind']:5} {item['ref']}")
    if len(todo) > 15:
        print(f"  ... ещё {len(todo) - 15}")

    if not args.apply:
        print("\ndry-run. Для записи добавьте --apply")
        return 0
    if not todo:
        print("нечего добавлять")
        return 0

    state_db = root / ".aiplat" / "state.db"
    backup = state_db.with_suffix(f".db.bak.{int(time.time())}")
    shutil.copy2(state_db, backup)
    print(f"бэкап: {backup}")

    db = Database(state_db)
    try:
        project = TaskRepository(db).get_project_by_root(root)
        if project is None:
            raise SystemExit(f"проект не найден по root_path={root}")
        repo = ContextRepository(db)
        for item in todo:
            repo.add_item(
                project.id,
                item["kind"],
                item["ref"],
                session_id=args.session,
                summary=item["summary"],
            )
        total = db.conn.execute(
            "select count(*) from context_items where project_id=? and session_id=?",
            (project.id, args.session),
        ).fetchone()[0]
        print(f"записано: {len(todo)}; всего в journal: {total}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
