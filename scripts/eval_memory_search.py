#!/usr/bin/env python3
"""Eval поиска памяти: FTS5 trigram+синонимы vs старый LIKE.

Прокси-набор: несколько утверждений и запросов с ожидаемым попаданием.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from aiplat import Database, TaskRepository
from aiplat.memory import CONFIRMED, SqliteMemory

STATEMENTS = [
    "Тестирование памяти проекта",
    "Ёлка и новогодние огни",
    "Каталоги репозитория описаны в docs",
    "Память хранится в SQLite",
    "Кэш инвалидируется по TTL",
    "Сборка идёт через Gradle",
    # отвлекающие
    "Пользователь предпочитает тёмную тему",
    "Сервер слушает порт 8080",
    "Логи пишутся в /var/log/project-a",
]

CASES = [
    ("тест", ["Тестирование памяти проекта"]),
    ("елка", ["Ёлка и новогодние огни"]),
    ("структура", ["Каталоги репозитория описаны в docs"]),
    ("память sqlite", ["Память хранится в SQLite"]),
    ("кэш ttl", ["Кэш инвалидируется по TTL"]),
    ("сборка gradle", ["Сборка идёт через Gradle"]),
]


def run(memory: SqliteMemory, project_id: str, fts: bool) -> dict:
    memory.db.fts_enabled = fts
    rows = []
    for query, expected in CASES:
        found = [item.statement for item in memory.search(project_id, query, limit=10)]
        hits = [item for item in expected if item in found]
        recall = len(hits) / len(expected) if expected else 0.0
        precision = len(hits) / len(found) if found else 0.0
        rows.append(
            {
                "query": query,
                "expected": expected,
                "found": found,
                "recall": recall,
                "precision": precision,
            }
        )
    return {
        "rows": rows,
        "recall": sum(row["recall"] for row in rows) / len(rows),
        "precision": sum(row["precision"] for row in rows) / len(rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--markdown")
    args = parser.parse_args()

    root = Path(tempfile.mkdtemp(prefix="memory-eval-"))
    try:
        db = Database(root / "state.db")
        try:
            project = TaskRepository(db).create_project("eval", str(root))
            memory = SqliteMemory(db)
            for statement in STATEMENTS:
                memory.add(project.id, statement, status=CONFIRMED)

            fts = run(memory, project.id, fts=True)
            like = run(memory, project.id, fts=False)
        finally:
            db.close()
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)

    lines = ["# Eval поиска памяти", ""]
    lines.append("| Запрос | FTS recall | LIKE recall | FTS precision | LIKE precision |")
    lines.append("|---|---:|---:|---:|---:|")
    for fts_row, like_row in zip(fts["rows"], like["rows"]):
        lines.append(
            f"| {fts_row['query']} | {fts_row['recall']:.2f} | "
            f"{like_row['recall']:.2f} | {fts_row['precision']:.2f} | "
            f"{like_row['precision']:.2f} |"
        )
    lines.append("")
    lines.append("## Агрегат")
    lines.append("")
    lines.append("| Метрика | FTS | LIKE |")
    lines.append("|---|---:|---:|")
    lines.append(f"| recall | {fts['recall']:.2f} | {like['recall']:.2f} |")
    lines.append(f"| precision | {fts['precision']:.2f} | {like['precision']:.2f} |")
    lines.append("")

    markdown = "\n".join(lines)
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
