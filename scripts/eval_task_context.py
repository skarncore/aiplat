#!/usr/bin/env python3
"""Task-level smoke eval context pack.

Для задач, где шаги ссылаются на файлы, берём раннюю половину путей как
текущий контекст, а позднюю — как ground truth. Проверяем:
* must-have (задача, acceptance) не потерян;
* сколько поздних файлов попало в пакет;
* бюджет и gaps.

Это proxy, не доказательство успеха задачи.
"""

from __future__ import annotations

import argparse
import os
import json
import re
import sqlite3
from pathlib import Path

from aiplat.context import build_pack
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

PROJECTS = Path(os.environ.get("AIPLAT_PROJECTS", Path.home() / "projects"))
PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|java|ts|tsx|js|jsx|md|json|ya?ml)")


def collect_paths_by_step(db, task_id: str, root: Path) -> list[tuple[int, list[str]]]:
    rows = db.conn.execute(
        "SELECT ordinal, input_json, output_json FROM steps "
        "WHERE task_id = ? ORDER BY ordinal",
        (task_id,),
    ).fetchall()
    result: list[tuple[int, list[str]]] = []
    for row in rows:
        paths: list[str] = []
        for raw in (row["input_json"], row["output_json"]):
            if not raw:
                continue
            try:
                text = json.dumps(json.loads(raw), ensure_ascii=False)
            except Exception:
                text = str(raw)
            for match in PATH_RE.findall(text):
                path = Path(match)
                absolute = path if path.is_absolute() else root / path
                if absolute.is_file():
                    relative = absolute.resolve().relative_to(root.resolve()).as_posix()
                    if relative not in paths:
                        paths.append(relative)
        result.append((row["ordinal"], paths))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--budget", type=int, default=4000)
    parser.add_argument("--out", default="/tmp/task_context_eval.json")
    args = parser.parse_args()

    results = []
    for state in sorted(PROJECTS.glob("*/.aiplat/state.db")):
        root = state.parent.parent
        db = Database(state)
        try:
            repo = TaskRepository(db)
            project = repo.get_project_by_root(str(root.resolve()))
            if project is None:
                continue
            for task in repo.list_tasks(project.id):
                if len(results) >= args.limit:
                    break
                step_paths = collect_paths_by_step(db, task.id, root)
                nonempty = [(ordinal, paths) for ordinal, paths in step_paths if paths]
                if len(nonempty) < 2:
                    continue
                split_index = max(1, len(nonempty) // 2)
                split_ordinal = nonempty[split_index][0]
                early = [path for _, paths in nonempty[:split_index] for path in paths][:10]
                late = {
                    path
                    for _, paths in nonempty[split_index:]
                    for path in paths
                }
                if not early or not late:
                    continue
                pack = build_pack(
                    db,
                    project.id,
                    task_id=task.id,
                    files=early,
                    budget_tokens=args.budget,
                    step_limit=split_ordinal,
                    include_result=False,
                )
                candidates = {item["path"] for item in pack["files"]}
                candidates.update(
                    item["file"] for item in pack["symbols"] if item.get("file")
                )
                hits = late & candidates
                results.append(
                    {
                        "project": root.name,
                        "task": task.id,
                        "goal": task.goal[:100],
                        "early": len(early),
                        "late": len(late),
                        "hits": len(hits),
                        "recall": round(len(hits) / len(late), 3) if late else None,
                        "must_task": bool(pack["must"].get("task")),
                        "acceptance_ok": (
                            task.acceptance is None
                            or pack["must"]["task"]["acceptance"] == task.acceptance
                        ),
                        "open_steps": len(pack["must"]["task"]["open_steps"]),
                        "tokens": pack["budget"]["estimated_tokens"],
                        "gaps": pack["gaps"],
                    }
                )
        finally:
            db.close()
        if len(results) >= args.limit:
            break

    recalls = [item["recall"] for item in results if item["recall"] is not None]
    summary = {
        "tasks": len(results),
        "mean_recall": round(sum(recalls) / len(recalls), 3) if recalls else None,
        "min_recall": min(recalls) if recalls else None,
        "max_recall": max(recalls) if recalls else None,
        "must_task_ok": sum(1 for item in results if item["must_task"]),
        "acceptance_ok": sum(1 for item in results if item["acceptance_ok"]),
        "budget": args.budget,
    }
    Path(args.out).write_text(
        json.dumps({"summary": summary, "tasks": results}, ensure_ascii=False, indent=2)
    )

    print(f"{'project':24} {'task':24} {'early':>5} {'late':>5} {'hits':>5} {'recall':>7} {'tokens':>7}")
    for item in results:
        print(
            f"{item['project']:24} {item['task'][:24]:24} {item['early']:5} "
            f"{item['late']:5} {item['hits']:5} {item['recall']:7.1%} {item['tokens']:7}"
        )
    print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
