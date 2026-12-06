#!/usr/bin/env python3
"""PoC-оценка context pack на исторических сессиях OpenCode.

Идея: берём сессию, делим tool-события чтения/правки файлов на раннюю и
позднюю половину. По ранним файлам строим context pack (граф + память), затем
смотрим, попали ли в пакет файлы, которые реально использовались позже.

Это proxy-метрика retrieval, а не доказательство успеха задачи.
"""

from __future__ import annotations

import argparse
import os
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from aiplat.context import build_pack
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

DB_PATH = Path.home() / ".local/share/opencode/opencode.db"
PROJECTS = Path(os.environ.get("AIPLAT_PROJECTS", Path.home() / "projects"))


@dataclass
class Event:
    time: int
    kind: str
    path: str


def project_root(row) -> Path | None:
    value = row["worktree"] or row["directory"]
    if not value:
        return None
    return Path(value)


def normalize_path(root: Path, value: str | None) -> str | None:
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    text = relative.as_posix()
    if text.startswith(("node_modules/", "frontend/node_modules/")):
        return None
    return text


def tool_events(con, session_id: str, root: Path) -> list[Event]:
    events: list[Event] = []
    rows = con.execute(
        "SELECT time_created, data FROM session_message "
        "WHERE session_id = ? AND type = 'assistant' ORDER BY time_created, rowid",
        (session_id,),
    )
    for row in rows:
        data = json.loads(row["data"])
        for content in data.get("content") or []:
            if not isinstance(content, dict) or content.get("type") != "tool":
                continue
            name = content.get("name") or ""
            if name not in {"read", "edit", "write", "patch"}:
                continue
            state = content.get("state") or {}
            inputs = state.get("input") or {}
            raw = inputs.get("filePath") or inputs.get("path") or inputs.get("file")
            normalized = normalize_path(root, raw)
            if normalized:
                events.append(Event(row["time_created"], name, normalized))
    return events


def evaluate_session(con, session, budget: int, horizon: float, next_files: int) -> dict | None:
    root = project_root(session)
    if root is None:
        return None
    state_db = root / ".aiplat" / "state.db"
    if not state_db.is_file():
        return None
    events = tool_events(con, session["id"], root)
    files = [event.path for event in events]
    if len(files) < 10:
        return None
    split = max(1, min(len(files) - 1, int(len(files) * horizon)))
    early = list(dict.fromkeys(files[:split]))[:10]
    late = set(files[split:split + next_files])
    if not early or not late:
        return None

    db = Database(state_db)
    try:
        project = TaskRepository(db).get_project_by_root(str(root.resolve()))
        if project is None:
            return None
        pack = build_pack(
            db,
            project.id,
            files=early,
            budget_tokens=budget,
        )
    finally:
        db.close()

    candidates = {item["path"] for item in pack["files"]}
    for item in pack["symbols"]:
        if item.get("file"):
            candidates.add(item["file"])
    hit = late & candidates
    return {
        "project": root.name,
        "session": session["id"][:8] + "…",
        "files_total": len(set(files)),
        "early": len(early),
        "late": len(late),
        "candidate_files": len(candidates),
        "hits": len(hit),
        "recall": round(len(hit) / len(late), 3) if late else None,
        "pack_tokens": pack["budget"]["estimated_tokens"],
        "gaps": pack["gaps"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="PoC eval context pack")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--budget", type=int, default=4000)
    parser.add_argument("--horizon", type=float, default=0.5)
    parser.add_argument("--next", type=int, default=3, help="сколько следующих файлов считать ground truth")
    parser.add_argument("--out", default="/tmp/context_pack_eval.json")
    args = parser.parse_args()

    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    sessions = list(
        con.execute(
            "SELECT s.*, p.worktree FROM session_v2 s "
            "LEFT JOIN project p ON p.id = s.project_id "
            "ORDER BY s.time_created DESC"
        )
    )
    results = []
    for session in sessions:
        if len(results) >= args.limit:
            break
        try:
            result = evaluate_session(con, session, args.budget, args.horizon, args.next)
        except Exception as error:  # noqa: BLE001 — eval не должен падать на одной сессии
            result = {
                "project": (project_root(session) or Path("?")).name,
                "session": session["id"][:8] + "…",
                "error": f"{type(error).__name__}: {error}",
            }
        if result:
            results.append(result)
    con.close()

    recalls = [item["recall"] for item in results if item.get("recall") is not None]
    summary = {
        "sessions": len(results),
        "mean_recall": round(sum(recalls) / len(recalls), 3) if recalls else None,
        "min_recall": min(recalls) if recalls else None,
        "max_recall": max(recalls) if recalls else None,
        "budget": args.budget,
        "horizon": args.horizon,
        "next_files": args.next,
    }
    payload = {"summary": summary, "sessions": results}
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    print(f"{'project':24} {'session':12} {'early':>5} {'late':>5} {'hits':>5} {'recall':>7} {'tokens':>7}")
    for item in results:
        if "error" in item:
            print(f"{item['project']:24} {item['session']:12} ERROR {item['error'][:50]}")
            continue
        print(
            f"{item['project']:24} {item['session']:12} {item['early']:5} "
            f"{item['late']:5} {item['hits']:5} {item['recall']:7.1%} "
            f"{item['pack_tokens']:7}"
        )
    print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
