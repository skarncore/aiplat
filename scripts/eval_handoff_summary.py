#!/usr/bin/env python3
"""Сводит результаты A/B handoff в таблицы и проверяет quality/volume gates.

Читает JSON от eval_handoff_ab.py и печатает Markdown.
Метрики объёма: cache_read и prompt_total — главные (именно тут перерасход).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _summarize(rows: list[dict]) -> dict:
    total = {
        "runs": len(rows),
        "accepted": sum(1 for r in rows if r["accepted"]),
        "input": 0,
        "cache_read": 0,
        "cache_write": 0,
        "output": 0,
        "reasoning": 0,
        "messages": 0,
        "seconds": 0.0,
        "pack_tokens": 0,
    }
    for row in rows:
        t = row.get("tokens") or {}
        total["input"] += t.get("input", 0)
        total["cache_read"] += t.get("cache_read", 0)
        total["cache_write"] += t.get("cache_write", 0)
        total["output"] += t.get("output", 0)
        total["reasoning"] += t.get("reasoning", 0)
        total["messages"] += t.get("assistant_messages", 0)
        total["seconds"] += row.get("seconds", 0.0)
        total["pack_tokens"] += row.get("pack_tokens", 0)
    total["prompt_total"] = (
        total["input"] + total["cache_read"] + total["cache_write"]
    )
    total["total"] = total["prompt_total"] + total["output"] + total["reasoning"]
    total["cache_read_per_message"] = (
        total["cache_read"] / total["messages"] if total["messages"] else 0.0
    )
    return total


def _pct(base: float, other: float) -> str:
    if not base:
        return "n/a"
    return f"{(other - base) / base * 100:+.1f}%"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "path",
        nargs="?",
        default="docs/analysis/handoff-ab-results.json",
    )
    parser.add_argument("--markdown", help="куда сохранить Markdown")
    args = parser.parse_args()

    data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    rows = data.get("tasks", [])
    baseline = [r for r in rows if r["condition"] == "baseline"]
    pack = [r for r in rows if r["condition"] == "pack"]
    b = _summarize(baseline)
    p = _summarize(pack)

    lines = ["# A/B handoff: full context vs context pack", ""]
    lines.append(f"Задач: {len({r['task'] for r in rows})}, прогонов: {len(rows)}")
    lines.append("")

    lines.append("## Качество")
    lines.append("")
    lines.append("| Плечо | Acceptance | Прогонов |")
    lines.append("|---|---:|---:|")
    lines.append(f"| baseline | {b['accepted']}/{b['runs']} | {b['runs']} |")
    lines.append(f"| pack | {p['accepted']}/{p['runs']} | {p['runs']} |")
    lines.append("")

    lines.append("## Объём (главные метрики)")
    lines.append("")
    lines.append("| Метрика | baseline | pack | Δ |")
    lines.append("|---|---:|---:|---:|")
    for label, key in [
        ("cache_read", "cache_read"),
        ("prompt_total", "prompt_total"),
        ("input (fresh)", "input"),
        ("cache_write", "cache_write"),
        ("cache_read / сообщение", "cache_read_per_message"),
        ("output", "output"),
        ("reasoning", "reasoning"),
        ("output + reasoning", "__out_reasoning__"),
        ("total (prompt+out+reason)", "total"),
        ("pack_tokens", "pack_tokens"),
        ("секунды", "seconds"),
    ]:
        if key == "__out_reasoning__":
            bv = b["output"] + b["reasoning"]
            pv = p["output"] + p["reasoning"]
        else:
            bv = b[key]
            pv = p[key]
        if isinstance(bv, float):
            lines.append(f"| {label} | {bv:.1f} | {pv:.1f} | {_pct(bv, pv)} |")
        else:
            lines.append(f"| {label} | {bv} | {pv} | {_pct(bv, pv)} |")
    lines.append("")

    quality_gate = p["accepted"] >= b["accepted"] and p["accepted"] == p["runs"]
    volume_gate = p["cache_read"] <= b["cache_read"] and p["prompt_total"] < b["prompt_total"]
    lines.append("## Гейты")
    lines.append("")
    lines.append(f"- quality_gate (acceptance B≥A и 100%): **{'PASS' if quality_gate else 'FAIL'}**")
    lines.append(
        f"- volume_gate (cache_read B≤A и prompt_total B<A): **{'PASS' if volume_gate else 'FAIL'}**"
    )
    lines.append(
        f"- итог: **{'включать можно' if quality_gate and volume_gate else 'не включать'}**"
    )
    lines.append("")

    lines.append("## По задачам: все типы токенов (baseline → pack)")
    lines.append("")
    lines.append(
        "| Задача | acc b/p | input | cache_read | cache_write | output | reasoning | prompt_total | total |"
    )
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    by_task: dict[str, dict[str, dict]] = {}
    for row in rows:
        by_task.setdefault(row["task"], {})[row["condition"]] = row

    def _num(pair: dict, key: str) -> str:
        bt = (pair.get("baseline") or {}).get("tokens") or {}
        pt = (pair.get("pack") or {}).get("tokens") or {}
        return f"{bt.get(key, 0)} → {pt.get(key, 0)}"

    def _pt(pair: dict) -> str:
        bt = (pair.get("baseline") or {}).get("tokens") or {}
        pt = (pair.get("pack") or {}).get("tokens") or {}
        bsum = bt.get("input", 0) + bt.get("cache_read", 0) + bt.get("cache_write", 0)
        psum = pt.get("input", 0) + pt.get("cache_read", 0) + pt.get("cache_write", 0)
        return f"{bsum} → {psum}"

    def _tot(pair: dict) -> str:
        bt = (pair.get("baseline") or {}).get("tokens") or {}
        pt = (pair.get("pack") or {}).get("tokens") or {}
        bsum = (
            bt.get("input", 0)
            + bt.get("cache_read", 0)
            + bt.get("cache_write", 0)
            + bt.get("output", 0)
            + bt.get("reasoning", 0)
        )
        psum = (
            pt.get("input", 0)
            + pt.get("cache_read", 0)
            + pt.get("cache_write", 0)
            + pt.get("output", 0)
            + pt.get("reasoning", 0)
        )
        return f"{bsum} → {psum}"

    for task_id in sorted(by_task):
        pair = by_task[task_id]
        br = pair.get("baseline", {})
        pr = pair.get("pack", {})
        acc = f"{int(bool(br.get('accepted')))}/{int(bool(pr.get('accepted')))}"
        lines.append(
            f"| {task_id} | {acc} | {_num(pair, 'input')} | "
            f"{_num(pair, 'cache_read')} | {_num(pair, 'cache_write')} | "
            f"{_num(pair, 'output')} | {_num(pair, 'reasoning')} | "
            f"{_pt(pair)} | {_tot(pair)} |"
        )
    lines.append("")

    markdown = "\n".join(lines)
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
