"""Замер индексации на синтетическом Java-проекте.

    python scripts/bench_index.py --files 300

Генерирует N классов с вызовами через цепочку, индексирует во временном
каталоге и печатает время и размеры. Ничего не пишет в репозиторий.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from aiplat.codeintel import CodeIndexRepository, CodeIntel, JavaAdapter
from aiplat.storage import Database
from aiplat.tasks import TaskRepository


def generate(root: Path, count: int) -> None:
    package = root / "src" / "main" / "java" / "bench"
    package.mkdir(parents=True)

    for index in range(count):
        if index == 0:
            body = "        return x + 1;\n"
        else:
            body = (
                f"        return new C{index - 1}().value(x) + 1;\n"
            )
        source = (
            "package bench;\n\n"
            f"public class C{index} {{\n"
            "    public int value(int x) {\n"
            f"{body}"
            "    }\n"
            "}\n"
        )
        (package / f"C{index}.java").write_text(source, encoding="utf-8")


def timed(label: str, action, results: dict[str, float]):
    started = time.monotonic()
    value = action()
    results[label] = round((time.monotonic() - started) * 1000, 2)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Замер индексации aiplat")
    parser.add_argument("--files", type=int, default=300)
    args = parser.parse_args(argv)

    results: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="aiplat-bench-") as temporary:
        root = Path(temporary) / "bench"
        generate(root, args.files)

        db = Database(root / ".aiplat" / "state.db")
        try:
            project = TaskRepository(db).create_project("bench", str(root))
            cache = Path(temporary) / "cache"
            adapter = JavaAdapter(cache_dir=cache)

            payload = timed("index_ms", lambda: adapter.index(root), results)
            meta = timed(
                "store_ms",
                lambda: CodeIndexRepository(db).replace(project.id, payload),
                results,
            )
            intel = CodeIntel(db)
            middle = f"bench.C{args.files // 2}#value(int)"

            found = timed(
                "find_ms",
                lambda: intel.find_symbol(project.id, f"C{args.files // 2}"),
                results,
            )
            callers = timed(
                "callers_ms",
                lambda: intel.callers(project.id, middle),
                results,
            )
            trace = timed(
                "trace_ms",
                lambda: intel.trace(project.id, f"bench.C{args.files - 1}#value(int)", depth=5),
                results,
            )

            report = {
                "files": meta.files,
                "symbols": meta.symbols,
                "calls": meta.calls,
                "unresolved_calls": meta.unresolved_calls,
                "db_bytes": sum(
                    path.stat().st_size
                    for path in (
                        root / ".aiplat" / "state.db",
                        root / ".aiplat" / "state.db-wal",
                        root / ".aiplat" / "state.db-shm",
                    )
                    if path.exists()
                ),
                "timings_ms": results,
                "query_sizes": {
                    "found": len(found),
                    "callers": len(callers),
                    "trace_nodes": len(trace["nodes"]),
                },
            }
        finally:
            db.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
