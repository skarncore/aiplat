#!/usr/bin/env python3
"""Сводка A/B по 5 задачам: model vs hybrid."""

from __future__ import annotations

import argparse
import json
import statistics as st
from pathlib import Path


def metrics(run: dict) -> dict:
    t = run.get("tokens") or {}
    prompt = t.get("input", 0) + t.get("cache_read", 0) + t.get("cache_write", 0)
    return {
        "accepted": bool(run.get("accepted")),
        "seconds": run.get("seconds", 0.0),
        "tools": t.get("tool_calls", 0),
        "input": t.get("input", 0),
        "cache": t.get("cache_read", 0),
        "output": t.get("output", 0),
        "reasoning": t.get("reasoning", 0),
        "prompt": prompt,
        "total": prompt + t.get("output", 0) + t.get("reasoning", 0),
    }


def pct(base: float, other: float) -> str:
    if not base:
        return "n/a"
    return f"{(other - base) / base * 100:+.1f}%"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default="docs/analysis/compaction-tasks.json")
    parser.add_argument("--markdown")
    args = parser.parse_args()

    data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    runs = data.get("runs", [])
    by_task: dict[str, dict[str, dict]] = {}
    for run in runs:
        by_task.setdefault(run.get("task", "unknown"), {})[run["mode"]] = run

    lines = ["# A/B по 5 задачам: model vs hybrid", ""]
    lines.append(f"Задач: {len(by_task)}, прогонов: {len(runs)}")
    lines.append("")
    lines.append(
        "| Задача | acc m/h | total m/h | cache m/h | input m/h | tools m/h | time m/h |"
    )
    lines.append("|---|---|---|---:|---:|---:|---:|")
    model_all, hybrid_all = [], []
    for task_id in sorted(by_task):
        pair = by_task[task_id]
        m = metrics(pair["model"]) if "model" in pair else None
        h = metrics(pair["hybrid"]) if "hybrid" in pair else None
        if not m or not h:
            continue
        model_all.append(m)
        hybrid_all.append(h)
        lines.append(
            f"| {task_id} | {int(m['accepted'])}/{int(h['accepted'])} | "
            f"{m['total']} / {h['total']} | {m['cache']} / {h['cache']} | "
            f"{m['input']} / {h['input']} | {m['tools']} / {h['tools']} | "
            f"{m['seconds']} / {h['seconds']} |"
        )
    lines.append("")

    if model_all and hybrid_all:
        def agg(rows: list[dict], key: str, mode: str = "sum") -> float:
            values = [r[key] for r in rows]
            return sum(values) if mode == "sum" else st.median(values)

        lines.append("## Агрегат")
        lines.append("")
        lines.append("| Метрика | model | hybrid | Δ |")
        lines.append("|---|---:|---:|---:|")
        for label, key, mode in [
            ("acceptance", "accepted", "sum"),
            ("total (сумма)", "total", "sum"),
            ("total (медиана)", "total", "median"),
            ("cache_read (сумма)", "cache", "sum"),
            ("cache_read (медиана)", "cache", "median"),
            ("input (сумма)", "input", "sum"),
            ("input (медиана)", "input", "median"),
            ("tools (сумма)", "tools", "sum"),
            ("tools (медиана)", "tools", "median"),
            ("время (сумма)", "seconds", "sum"),
        ]:
            b = agg(model_all, key, mode)
            h = agg(hybrid_all, key, mode)
            if key == "accepted":
                lines.append(f"| {label} | {int(b)}/{len(model_all)} | {int(h)}/{len(hybrid_all)} | — |")
            elif isinstance(b, float):
                lines.append(f"| {label} | {b:.1f} | {h:.1f} | {pct(b, h)} |")
            else:
                lines.append(f"| {label} | {b} | {h} | {pct(b, h)} |")
        lines.append("")

        lines.append("## Вывод")
        lines.append("")
        lines.append(
            f"- acceptance: model {sum(1 for r in model_all if r['accepted'])}/{len(model_all)}, "
            f"hybrid {sum(1 for r in hybrid_all if r['accepted'])}/{len(hybrid_all)}"
        )
        lines.append(
            f"- total: {pct(sum(r['total'] for r in model_all), sum(r['total'] for r in hybrid_all))}"
        )
        lines.append(
            f"- fresh input: {pct(sum(r['input'] for r in model_all), sum(r['input'] for r in hybrid_all))}"
        )
        lines.append("")

    markdown = "\n".join(lines)
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
