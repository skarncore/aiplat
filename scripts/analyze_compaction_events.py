#!/usr/bin/env python3
"""Анализ реальных компакций aiplat-context.

Источник: `<project>/.aiplat/compaction_events.jsonl` (пишет плагин) +
`opencode.db` (токены/стоимость сообщений компакции).

Секреты и текст summary не читаются: только метрики.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics as st
from pathlib import Path

OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"
# Событие пишется хуком до генерации summary, а сообщение компакции —
# после неё. Долгая summary сдвигает запись на минуты, поэтому окно широкое.
JOIN_WINDOW_MS = 15 * 60_000


def read_events(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def compaction_message(db: Path, session_id: str, at: int) -> dict | None:
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute(
            "select data, time_created from session_message "
            "where session_id=? and type='compaction' "
            "and time_created between ? and ? "
            "order by abs(time_created - ?) limit 1",
            (session_id, at - 5_000, at + JOIN_WINDOW_MS, at),
        ).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    try:
        data = json.loads(row["data"])
    except json.JSONDecodeError:
        return None
    tokens = data.get("tokens") or {}
    cache = tokens.get("cache") or {}
    return {
        "message_created": row["time_created"],
        "model": data.get("model") or {},
        "summary_chars": len(data.get("summary") or ""),
        "input": tokens.get("input", 0) or 0,
        "output": tokens.get("output", 0) or 0,
        "reasoning": tokens.get("reasoning", 0) or 0,
        "cache_read": cache.get("read", 0) or 0,
        "cache_write": cache.get("write", 0) or 0,
        "cost": data.get("cost", 0) or 0,
    }


def median(values: list[float]) -> float:
    return st.median(values) if values else 0.0


def event_summary_chars(event: dict) -> int:
    """Длина summary: из события, иначе из записи компакции.

    При fallback на модель событие фиксирует 0 (summary ещё не создана),
    поэтому реальная длина берётся из `session_message`.
    """
    own = int(event.get("summary_chars") or 0)
    if own:
        return own
    return int((event.get("message") or {}).get("summary_chars") or 0)


def p90(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="корень проекта")
    parser.add_argument("--opencode-db", default=str(OPENCODE_DB))
    parser.add_argument("--markdown")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    events_path = root / ".aiplat" / "compaction_events.jsonl"
    events = read_events(events_path)
    db = Path(args.opencode_db)

    for event in events:
        joined = compaction_message(db, event.get("session_id", ""), int(event.get("at", 0)))
        if joined:
            event["message"] = joined

    lines = ["# Анализ реальных компакций", ""]
    lines.append(f"Проект: `{root}`")
    lines.append(f"Событий: {len(events)}")
    if not events:
        lines.append("")
        lines.append("Пока нет данных: `compaction_events.jsonl` появится после первой компакции.")
        markdown = "\n".join(lines)
        print(markdown)
        if args.markdown:
            Path(args.markdown).write_text(markdown, encoding="utf-8")
        return 0

    by_mode: dict[str, list[dict]] = {}
    for event in events:
        by_mode.setdefault(str(event.get("mode") or "?"), []).append(event)

    fallbacks = [e for e in events if e.get("fallback")]
    degraded = [e for e in events if e.get("degraded")]
    pack_tokens = [float(e.get("pack_tokens") or 0) for e in events]
    summary_chars = [float(event_summary_chars(e)) for e in events]

    lines.append("")
    lines.append("## Общее")
    lines.append("")
    lines.append(f"- fallback на модель: {len(fallbacks)} ({len(fallbacks) / len(events) * 100:.1f}%)")
    lines.append(f"- degraded pack: {len(degraded)} ({len(degraded) / len(events) * 100:.1f}%)")
    lines.append(f"- pack tokens: медиана {median(pack_tokens):.0f}, p90 {p90(pack_tokens):.0f}")
    lines.append(f"- summary chars: медиана {median(summary_chars):.0f}, p90 {p90(summary_chars):.0f}")
    lines.append("")

    lines.append("## По режимам")
    lines.append("")
    lines.append("| mode | events | fallback | pack med | summary med | compaction tokens med | cost sum |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for mode, items in sorted(by_mode.items()):
        modes_fallback = sum(1 for e in items if e.get("fallback"))
        packs = [float(e.get("pack_tokens") or 0) for e in items]
        summaries = [float(event_summary_chars(e)) for e in items]
        tokens = [
            float(
                (e.get("message") or {}).get("input", 0)
                + (e.get("message") or {}).get("cache_read", 0)
                + (e.get("message") or {}).get("cache_write", 0)
            )
            for e in items
            if e.get("message")
        ]
        costs = [float((e.get("message") or {}).get("cost", 0)) for e in items]
        lines.append(
            f"| {mode} | {len(items)} | {modes_fallback} | "
            f"{median(packs):.0f} | {median(summaries):.0f} | "
            f"{median(tokens):.0f} | {sum(costs):.2f} |"
        )
    lines.append("")

    lines.append("## Последние события")
    lines.append("")
    lines.append("| at | mode | reason | pack | files | decisions | fallback | summary |")
    lines.append("|---|---|---|---:|---:|---:|---|---:|")
    for event in events[-15:]:
        lines.append(
            f"| {event.get('at')} | {event.get('mode')} | {event.get('reason')} | "
            f"{event.get('pack_tokens')} | {event.get('files')} | "
            f"{event.get('decisions')} | {event.get('fallback') or '—'} | "
            f"{event_summary_chars(event)} |"
        )
    lines.append("")

    markdown = "\n".join(lines)
    print(markdown)
    if args.markdown:
        Path(args.markdown).write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
