#!/usr/bin/env python3
"""Разбор использования графа кода aiplat по базе OpenCode (read-only).

Данные берутся из `~/.local/share/opencode/opencode.db`: у каждого вызова
инструмента в `session_part` лежат `input` и `content` (JSON-ответ), поэтому
можно считать не только число вызовов, но и результативность, стоимость в
символах/токенах и использование найденного дальше по сессии.

Скрипт ничего не изменяет в базе и не печатает секреты или содержимое
пользовательских сообщений: только имена инструментов, запросы к графу и
агрегированные метрики.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DEFAULT_DB = Path.home() / ".local/share/opencode/opencode.db"
GRAPH_PREFIX = "aiplat-graph_"
GRAPH_TOOLS = {
    "code_find_symbol",
    "code_definition",
    "code_callers",
    "code_callees",
    "code_trace",
    "code_dependencies",
    "code_symbol_context",
    "code_reindex",
    "code_index_status",
    "code_project_info",
}
GRAPH_VIA_EXECUTE = re.compile(r"tools\.aiplat\.(code_[a-z_]+)\(")
EXECUTE_TOOLS = ("read", "edit", "write", "grep", "glob", "shell")


def parse_day(value: str) -> dt.datetime:
    return dt.datetime.strptime(value, "%Y-%m-%d").astimezone()


def day_start(day: dt.date) -> int:
    value = dt.datetime(day.year, day.month, day.day).astimezone()
    return int(value.timestamp() * 1000)


def iso_day(ts_ms: int) -> str:
    return dt.datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")


def _content_text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(
            str(item.get("text") or "")
            for item in content
            if isinstance(item, dict)
        )
    if isinstance(content, str):
        return content
    return ""


def _json_or_empty(text: str) -> dict:
    try:
        value = json.loads(text) if text else {}
    except Exception:  # noqa: BLE001 - повреждённый вывод не должен ронять отчёт
        return {}
    return value if isinstance(value, dict) else {}


class UsageDb:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self.con.row_factory = sqlite3.Row

    def close(self) -> None:
        self.con.close()

    def graph_calls(self, start: int, end: int) -> list[dict]:
        rows = self.con.execute(
            """
            select sp.session_id, sp.call_id, cast(sp.time_created as integer) as tc,
                   sp.data, s.directory, s.title
            from session_part sp
            join session_v2 s on s.id = sp.session_id
            where sp.type = 'tool'
              and json_extract(sp.data, '$.name') like 'aiplat-graph_%'
              and cast(sp.time_created as integer) >= ?
              and cast(sp.time_created as integer) < ?
            order by cast(sp.time_created as integer), sp.ordinal
            """,
            (start, end),
        ).fetchall()
        calls = []
        for row in rows:
            data = json.loads(row["data"])
            state = data.get("state") or {}
            name = str(data.get("name") or "").removeprefix(GRAPH_PREFIX)
            content = _content_text(state.get("content"))
            payload = _json_or_empty(content)
            body = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            calls.append(
                {
                    "session_id": row["session_id"],
                    "call_id": row["call_id"],
                    "time": row["tc"],
                    "directory": row["directory"],
                    "title": row["title"] or "",
                    "tool": name,
                    "status": state.get("status"),
                    "input": state.get("input") or {},
                    "content": content,
                    "ok": payload.get("ok"),
                    "data": body,
                }
            )
        return calls

    def execute_graph_mentions(self, start: int, end: int) -> Counter:
        counter: Counter = Counter()
        rows = self.con.execute(
            """
            select json_extract(data, '$.state.input.code') as code
            from session_part
            where type = 'tool'
              and json_extract(data, '$.name') = 'execute'
              and cast(time_created as integer) >= ?
              and cast(time_created as integer) < ?
            """,
            (start, end),
        ).fetchall()
        for row in rows:
            for name in GRAPH_VIA_EXECUTE.findall(str(row["code"] or "")):
                counter[name] += 1
        return counter

    def assistant_tokens(self, start: int, end: int) -> dict[str, int]:
        totals = Counter()
        rows = self.con.execute(
            """
            select json_extract(data, '$.tokens') as tokens
            from session_message
            where type = 'assistant'
              and cast(time_created as integer) >= ?
              and cast(time_created as integer) < ?
            """,
            (start, end),
        ).fetchall()
        for row in rows:
            raw = row["tokens"]
            if not raw:
                continue
            try:
                tokens = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(tokens, dict):
                continue
            for key in ("input", "output", "reasoning"):
                value = tokens.get(key)
                if isinstance(value, (int, float)):
                    totals[key] += int(value)
            cache = tokens.get("cache")
            if isinstance(cache, dict):
                for key in ("read", "write"):
                    value = cache.get(key)
                    if isinstance(value, (int, float)):
                        totals[f"cache_{key}"] += int(value)
        return dict(totals)

    def next_tool_inputs(self, session_id: str, after_ms: int, limit: int = 8) -> list[dict]:
        rows = self.con.execute(
            """
            select json_extract(data, '$.name') as name,
                   json_extract(data, '$.state.input') as inp,
                   cast(time_created as integer) as tc
            from session_part
            where session_id = ?
              and type = 'tool'
              and cast(time_created as integer) >= ?
            order by cast(time_created as integer), ordinal
            limit ?
            """,
            (session_id, after_ms + 1, limit),
        ).fetchall()
        result = []
        for row in rows:
            inp = row["inp"]
            try:
                parsed = json.loads(inp) if isinstance(inp, str) and inp else {}
            except Exception:  # noqa: BLE001
                parsed = {}
            result.append({"name": row["name"], "input": parsed})
        return result

    def sessions_with_tools(self, start: int, end: int) -> int:
        row = self.con.execute(
            """
            select count(distinct session_id) as n
            from session_part
            where type = 'tool'
              and cast(time_created as integer) >= ?
              and cast(time_created as integer) < ?
            """,
            (start, end),
        ).fetchone()
        return int(row["n"] or 0)


def _query_style(query: str) -> str:
    if not query:
        return "empty"
    if "/" in query or ":" in query:
        return "path/line"
    if "." in query:
        return "qualified"
    if re.search(r"[A-Z]", query):
        return "camelCase"
    return "snake/other"


def follow_through(db: UsageDb, calls: list[dict], window: int = 8) -> dict[str, int]:
    hits = 0
    followed = 0
    for call in calls:
        if call["tool"] != "code_find_symbol" or call["status"] != "completed":
            continue
        symbols = call["data"].get("symbols") or []
        if not symbols:
            continue
        hits += 1
        files = {str(s.get("file") or "") for s in symbols if s.get("file")}
        query = str(call["input"].get("query") or call["input"].get("name") or "")
        next_calls = db.next_tool_inputs(call["session_id"], call["time"], limit=window)
        found = False
        for item in next_calls:
            name = str(item.get("name") or "")
            if not (
                name in EXECUTE_TOOLS
                or name.startswith(GRAPH_PREFIX)
                or name == "execute"
            ):
                continue
            blob = json.dumps(item.get("input"), ensure_ascii=False, sort_keys=True)
            if any(path and path in blob for path in files) or (query and query in blob):
                found = True
                break
        if found:
            followed += 1
    return {
        "hits": hits,
        "followed": followed,
        "window": window,
        "rate": round(followed / hits, 3) if hits else 0.0,
    }


def analyze(db: UsageDb, start: int, end: int) -> dict:
    calls = db.graph_calls(start, end)
    execute_graph = db.execute_graph_mentions(start, end)
    tokens = db.assistant_tokens(start, end)

    by_tool = Counter(call["tool"] for call in calls)
    by_project = Counter(Path(call["directory"]).name for call in calls)
    by_status = Counter(str(call["status"]) for call in calls)
    by_day = Counter(iso_day(call["time"]) for call in calls)

    chars_by_tool: Counter = Counter()
    chars_total = 0
    for call in calls:
        length = len(call["content"])
        chars_by_tool[call["tool"]] += length
        chars_total += length

    errors = [call for call in calls if call["status"] == "error"]

    find_calls = [c for c in calls if c["tool"] == "code_find_symbol" and c["status"] == "completed"]
    find_counts = [int(c["data"].get("count") or 0) for c in find_calls]
    find_queries = [str(c["input"].get("query") or c["input"].get("name") or "") for c in find_calls]
    find_misses = [q for q, n in zip(find_queries, find_counts) if n == 0]
    query_dups = Counter(q for q in find_queries if q)
    duplicate_extras = sum(v - 1 for v in query_dups.values() if v > 1)

    ctx_calls = [
        c for c in calls if c["tool"] == "code_symbol_context" and c["status"] == "completed"
    ]
    ctx_found = sum(1 for c in ctx_calls if c["data"].get("symbol_found"))
    ctx_with_candidates = sum(
        1
        for c in ctx_calls
        if not c["data"].get("symbol_found") and c["data"].get("candidates")
    )

    status_calls = [
        c for c in calls if c["tool"] == "code_index_status" and c["status"] == "completed"
    ]
    status_stale = sum(1 for c in status_calls if (c["data"].get("index") or {}).get("stale"))
    status_empty_args = sum(1 for c in status_calls if not c["input"])

    graph_tokens_est = round(chars_total / 4)
    input_tokens = int(tokens.get("input") or 0)
    prompt_total = input_tokens + int(tokens.get("cache_read") or 0) + int(tokens.get("cache_write") or 0)
    follow = follow_through(db, calls)

    return {
        "range": {"start": iso_day(start), "end": iso_day(end - 1)},
        "calls": len(calls),
        "sessions": len({c["session_id"] for c in calls}),
        "sessions_with_tools": db.sessions_with_tools(start, end),
        "by_tool": dict(by_tool),
        "by_project": dict(by_project),
        "by_status": dict(by_status),
        "by_day": dict(sorted(by_day.items())),
        "errors": len(errors),
        "content_chars": chars_total,
        "content_chars_by_tool": dict(chars_by_tool),
        "graph_tokens_est": graph_tokens_est,
        "assistant_tokens": {
            "input": input_tokens,
            "output": int(tokens.get("output") or 0),
            "reasoning": int(tokens.get("reasoning") or 0),
            "cache_read": int(tokens.get("cache_read") or 0),
            "cache_write": int(tokens.get("cache_write") or 0),
            "prompt_total": prompt_total,
        },
        "graph_share_of_input": round(graph_tokens_est / input_tokens, 4) if input_tokens else 0.0,
        "find_symbol": {
            "calls": len(find_calls),
            "hits": len(find_calls) - len(find_misses),
            "misses": len(find_misses),
            "hit_rate": round((len(find_calls) - len(find_misses)) / len(find_calls), 3)
            if find_calls
            else 0.0,
            "avg_count": round(sum(find_counts) / len(find_counts), 2) if find_counts else 0.0,
            "max_count": max(find_counts) if find_counts else 0,
            "duplicate_extras": duplicate_extras,
            "query_styles": dict(Counter(_query_style(q) for q in find_queries)),
            "miss_examples": find_misses[:10],
        },
        "symbol_context": {
            "calls": len(ctx_calls),
            "found": ctx_found,
            "found_rate": round(ctx_found / len(ctx_calls), 3) if ctx_calls else 0.0,
            "misses_with_candidates": ctx_with_candidates,
            "avg_response_bytes": round(
                sum(len(c["content"]) for c in ctx_calls) / len(ctx_calls)
            )
            if ctx_calls
            else 0,
            "max_response_bytes": max((len(c["content"]) for c in ctx_calls), default=0),
        },
        "index_status": {
            "calls": len(status_calls),
            "stale_true": status_stale,
            "empty_args": status_empty_args,
        },
        "follow_through": follow,
        "graph_via_execute": dict(execute_graph),
    }


def trend_rows(db: UsageDb, start: int, days: int) -> list[dict]:
    rows = []
    for offset in range(days):
        day_start_ms = start + offset * 86_400_000
        day_end_ms = day_start_ms + 86_400_000
        analysis = analyze(db, day_start_ms, day_end_ms)
        rows.append(
            {
                "day": iso_day(day_start_ms),
                "calls": analysis["calls"],
                "sessions": analysis["sessions"],
                "tools": analysis["by_tool"],
                "graph_tokens_est": analysis["graph_tokens_est"],
                "input": analysis["assistant_tokens"]["input"],
                "share": analysis["graph_share_of_input"],
                "errors": analysis["errors"],
                "find_calls": analysis["find_symbol"]["calls"],
                "find_hit_rate": analysis["find_symbol"]["hit_rate"],
                "follow_rate": analysis["follow_through"]["rate"],
            }
        )
    return rows


def render_markdown(analysis: dict, trend: list[dict]) -> str:
    lines: list[str] = []
    lines.append(
        f"## Использование графа кода, {analysis['range']['start']} — {analysis['range']['end']}"
    )
    lines.append("")
    lines.append(
        f"- Вызовов графа: **{analysis['calls']}** в {analysis['sessions']} сессиях "
        f"(из {analysis['sessions_with_tools']} сессий с инструментами); ошибок: {analysis['errors']}."
    )
    lines.append(
        f"- Оценка объёма ответов: **{analysis['content_chars']:,} символов** ≈ "
        f"{analysis['graph_tokens_est']:,} токенов — {analysis['graph_share_of_input'] * 100:.2f}% "
        f"от input-токенов ({analysis['assistant_tokens']['input']:,})."
    )
    lines.append(
        f"- Follow-through: {analysis['follow_through']['followed']} из "
        f"{analysis['follow_through']['hits']} попаданий `find_symbol` "
        f"({analysis['follow_through']['rate'] * 100:.0f}%) использованы в следующих "
        f"{analysis['follow_through']['window']} вызовах."
    )
    lines.append("")
    lines.append("| Инструмент | Вызовов | Символов | ≈ токенов |")
    lines.append("|---|---:|---:|---:|")
    chars_by_tool = analysis["content_chars_by_tool"]
    for tool, count in sorted(analysis["by_tool"].items(), key=lambda item: -item[1]):
        chars = chars_by_tool.get(tool, 0)
        lines.append(f"| `{tool}` | {count} | {chars:,} | {round(chars / 4):,} |")
    lines.append("")
    lines.append("| Проект | Вызовов |")
    lines.append("|---|---:|")
    for project, count in sorted(analysis["by_project"].items(), key=lambda item: -item[1]):
        lines.append(f"| {project or '?'} | {count} |")
    lines.append("")
    find = analysis["find_symbol"]
    lines.append(
        f"**find_symbol:** {find['hits']}/{find['calls']} с результатом "
        f"({find['hit_rate'] * 100:.0f}%), в среднем {find['avg_count']} символов "
        f"(max {find['max_count']}), повторов {find['duplicate_extras']}. "
        f"Стили запросов: {find['query_styles']}."
    )
    if find["miss_examples"]:
        lines.append(f"Промахи (примеры): {', '.join(f'`{q}`' for q in find['miss_examples'])}.")
    ctx = analysis["symbol_context"]
    lines.append(
        f"**symbol_context:** найдено {ctx['found']}/{ctx['calls']} ({ctx['found_rate'] * 100:.0f}%), "
        f"промахов с кандидатами: {ctx['misses_with_candidates']}, средний ответ "
        f"{ctx['avg_response_bytes']:,} Б, max {ctx['max_response_bytes']:,} Б."
    )
    status = analysis["index_status"]
    lines.append(
        f"**index_status:** вызовов {status['calls']}, пустых аргументов {status['empty_args']}, "
        f"stale=true {status['stale_true']}."
    )
    if analysis["graph_via_execute"]:
        lines.append(f"Граф через `execute`: {analysis['graph_via_execute']}.")
    lines.append("")
    lines.append("| День | Вызовов графа | Сессий | ≈ токенов графа | Input | Доля | Ошибок | find_symbol | Hit rate | Follow-through |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for row in trend:
        lines.append(
            f"| {row['day']} | {row['calls']} | {row['sessions']} | {row['graph_tokens_est']:,} | "
            f"{row['input']:,} | {row['share'] * 100:.2f}% | {row['errors']} | "
            f"{row['find_calls']} | {row['find_hit_rate'] * 100:.0f}% | {row['follow_rate'] * 100:.0f}% |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="путь к opencode.db (read-only)")
    parser.add_argument("--days", type=int, default=7, help="сколько дней показать в тренде")
    parser.add_argument("--until", default=None, help="последний день включительно, YYYY-MM-DD (по умолчанию сегодня)")
    parser.add_argument("--json", action="store_true", help="вывести JSON вместо markdown")
    args = parser.parse_args(argv)

    db_path = Path(args.db).expanduser()
    if not db_path.exists():
        print(f"нет базы: {db_path}", file=sys.stderr)
        return 2
    last_day = parse_day(args.until).date() if args.until else dt.date.today()
    first_day = last_day - dt.timedelta(days=args.days - 1)
    start = day_start(first_day)
    end = day_start(last_day + dt.timedelta(days=1))

    db = UsageDb(db_path)
    try:
        analysis = analyze(db, start, end)
        trend = trend_rows(db, start, args.days)
    finally:
        db.close()

    if args.json:
        print(json.dumps({"analysis": analysis, "trend": trend}, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(analysis, trend))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
