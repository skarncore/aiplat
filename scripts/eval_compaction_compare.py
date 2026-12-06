#!/usr/bin/env python3
"""Сравнение двух прогонов A/B (model vs hybrid) по задачам."""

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
        "total": prompt + t.get("output", 0) + t.get("reasoning", 0),
    }


def pct(base: float, other: float) -> str:
    if not base:
        return "n/a"
    return f"{(other - base) / base * 100:+.1f}%"


def load_runs(paths: list[str]) -> list[dict]:
    runs = []
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        runs.extend(data.get("runs", []))
    return runs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--markdown")
    args = parser.parse_args()

    runs = load_runs(args.paths)
    # (task, mode) -> list[metrics]
    grouped: dict[tuple[str, str], list[dict]] = {}
    for run in runs:
        key = (run.get("task", "unknown"), run.get("mode", "unknown"))
        grouped.setdefault(key, []).append(metrics(run))

    tasks = sorted({task for task, _ in grouped})
    lines = ["# Сравнение прогонов A/B", ""]
    lines.append(f"Прогонов: {len(runs)}, задач: {len(tasks)}")
    lines.append("")
    lines.append("| Задача | model total | hybrid total | Δ | acc m/h |")
    lines.append("|---|---:|---:|---:|---|")
    model_all, hybrid_all = [], []
    for task in tasks:
        m = grouped.get((task, "model"), [])
        h = grouped.get((task, "hybrid"), [])
        if not m or not h:
            continue
        m_total = st.mean([x["total"] for x in m])
        h_total = st.mean([x["total"] for x in h])
        model_all.extend(m)
        hybrid_all.extend(h)
        acc = f"{sum(1 for x in m if x['accepted'])}/{sum(1 for x in h if x['accepted'])}"
        lines.append(
            f"| {task} | {m_total:.0f} | {h_total:.0f} | {pct(m_total, h_total)} | {acc} |"
        )
    lines.append("")

    if model_all and hybrid_all:
        lines.append("## Агрегат")
        lines.append("")
        lines.append("| Метрика | model | hybrid | Δ |")
        lines.append("|---|---:|---:|---:|")
        pairs = [
            ("acceptance", sum(1 for x in model_all if x["accepted"]), sum(1 for x in hybrid_all if x["accepted"])),
            ("total (сумма)", sum(x["total"] for x in model_all), sum(x["total"] for x in hybrid_all)),
            ("total (медиана)", st.median([x["total"] for x in model_all]), st.median([x["total"] for x in hybrid_all])),
            ("cache (сумма)", sum(x["cache"] for x in model_all), sum(x["cache"] for x in hybrid_all)),
            ("cache (медиана)", st.median([x["cache"] for x in model_all]), st.median([x["cache"] for x in hybrid_all])),
            ("input (сумма)", sum(x["input"] for x in model_all), sum(x["input"] for x in hybrid_all)),
            ("tools (сумма)", sum(x["tools"] for x in model_all), sum(x["tools"] for x in hybrid_all)),
            ("время (сумма)", sum(x["seconds"] for x in model_all), sum(x["seconds"] for x in hybrid_all)),
        ]
        for label, b, h in pairs:
            if label == "acceptance":
                lines.append(f"| {label} | {b}/{len(model_all)} | {h}/{len(hybrid_all)} | — |")
            else:
                lines.append(f"| {label} | {b:.0f} | {h:.0f} | {pct(b, h)} |")
        lines.append("")

    markdown = "\n".join(lines)
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
