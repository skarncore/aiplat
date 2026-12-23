"""Тесты разбора использования графа кода."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analyze_graph_usage.py"


def _load():
    spec = importlib.util.spec_from_file_location("analyze_graph_usage", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _part(name: str, inp: dict, output: dict, status: str = "completed") -> str:
    return json.dumps(
        {
            "name": name,
            "state": {
                "status": status,
                "input": inp,
                "content": [{"type": "text", "text": json.dumps(output)}],
            },
        },
        ensure_ascii=False,
    )


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "opencode.db"
    con = sqlite3.connect(path)
    con.execute(
        "create table session_v2 (id text, directory text, title text)"
    )
    con.execute(
        "create table session_part ("
        "message_id text, session_id text, ordinal integer, type text, call_id text,"
        "time_created integer, time_updated integer, data text)"
    )
    con.execute(
        "create table session_message ("
        "id text, session_id text, type text, seq integer, time_created integer,"
        "time_updated integer, data text)"
    )
    con.execute(
        "insert into session_v2 values ('ses_a', '/projects/demo', 'demo')"
    )
    rows = [
        (
            "m1",
            "ses_a",
            1,
            "tool",
            "c1",
            1000,
            1000,
            _part(
                "aiplat-graph_code_find_symbol",
                {"query": "foo_bar", "limit": 20},
                {
                    "ok": True,
                    "data": {
                        "count": 1,
                        "symbols": [
                            {
                                "id": "pkg.mod.foo_bar",
                                "name": "foo_bar",
                                "file": "pkg/mod.py",
                            }
                        ],
                    },
                },
            ),
        ),
        (
            "m2",
            "ses_a",
            2,
            "tool",
            "c2",
            1100,
            1100,
            _part(
                "read",
                {"filePath": "/projects/demo/pkg/mod.py"},
                {"content": "..."},
            ),
        ),
        (
            "m3",
            "ses_a",
            3,
            "tool",
            "c3",
            1200,
            1200,
            _part(
                "aiplat-graph_code_find_symbol",
                {"query": "missing_name"},
                {"ok": True, "data": {"count": 0, "symbols": []}},
            ),
        ),
        (
            "m4",
            "ses_a",
            4,
            "tool",
            "c4",
            1300,
            1300,
            _part(
                "aiplat-graph_code_symbol_context",
                {"symbol": "pkg/mod.py"},
                {
                    "ok": True,
                    "data": {"symbol_found": False, "candidates": [{"id": "pkg.mod"}]},
                },
            ),
        ),
        (
            "m5",
            "ses_a",
            5,
            "tool",
            "c5",
            1400,
            1400,
            _part(
                "aiplat-graph_code_index_status",
                {},
                {"ok": True, "data": {"index": {"stale": False}}},
            ),
        ),
        (
            "m6",
            "ses_a",
            6,
            "tool",
            "c6",
            1500,
            1500,
            _part(
                "execute",
                {"code": "await tools.aiplat.code_find_symbol({query: 'foo_bar'})"},
                {},
            ),
        ),
    ]
    con.executemany(
        "insert into session_part values (?, ?, ?, ?, ?, ?, ?, ?)", rows
    )
    tokens = json.dumps(
        {
            "input": 1000,
            "output": 10,
            "reasoning": 5,
            "cache": {"read": 500, "write": 0},
        }
    )
    con.execute(
        "insert into session_message values ('msg1', 'ses_a', 'assistant', 1, 1000, 1000, ?)",
        (json.dumps({"tokens": json.loads(tokens)}),),
    )
    con.commit()
    con.close()
    return path


def test_analyze_counts_hits_context_and_follow_through(tmp_path):
    module = _load()
    db = module.UsageDb(_db(tmp_path))
    try:
        result = module.analyze(db, 0, 10_000)
    finally:
        db.close()

    assert result["calls"] == 4
    assert result["by_tool"] == {
        "code_find_symbol": 2,
        "code_symbol_context": 1,
        "code_index_status": 1,
    }
    assert result["find_symbol"]["calls"] == 2
    assert result["find_symbol"]["hits"] == 1
    assert result["find_symbol"]["misses"] == 1
    assert result["find_symbol"]["miss_examples"] == ["missing_name"]
    assert result["symbol_context"]["calls"] == 1
    assert result["symbol_context"]["found"] == 0
    assert result["symbol_context"]["misses_with_candidates"] == 1
    assert result["index_status"]["calls"] == 1
    assert result["index_status"]["empty_args"] == 1
    assert result["follow_through"]["hits"] == 1
    assert result["follow_through"]["followed"] == 1
    assert result["follow_through"]["rate"] == 1.0
    assert result["graph_via_execute"] == {"code_find_symbol": 1}
    assert result["errors"] == 0
    assert result["assistant_tokens"]["input"] == 1000
    assert result["assistant_tokens"]["cache_read"] == 500


def test_markdown_contains_tool_and_trend(tmp_path):
    module = _load()
    db = module.UsageDb(_db(tmp_path))
    try:
        analysis = module.analyze(db, 0, 10_000)
        trend = module.trend_rows(db, 0, 1)
    finally:
        db.close()

    text = module.render_markdown(analysis, trend)

    assert "code_find_symbol" in text
    assert "find_symbol" in text
    assert "Follow-through" in text
