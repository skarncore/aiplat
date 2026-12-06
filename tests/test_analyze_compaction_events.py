"""Тесты анализа компакций."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analyze_compaction_events.py"


def _load():
    spec = importlib.util.spec_from_file_location("analyze_compaction_events", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_read_events_skips_bad_lines(tmp_path):
    module = _load()
    path = tmp_path / "events.jsonl"
    path.write_text(
        json.dumps({"mode": "hybrid", "pack_tokens": 100}) + "\n"
        + "{broken\n"
        + json.dumps({"mode": "model", "pack_tokens": 200}) + "\n",
        encoding="utf-8",
    )

    events = module.read_events(path)

    assert [event["mode"] for event in events] == ["hybrid", "model"]


def test_median_and_p90():
    module = _load()
    assert module.median([]) == 0.0
    assert module.median([1, 3, 2]) == 2
    assert module.p90([]) == 0.0
    assert module.p90(list(range(10))) == 8


def test_compaction_message_join(tmp_path):
    module = _load()
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table session_message(session_id text, type text, time_created integer, data text)"
    )
    payload = {
        "summary": "x" * 50,
        "tokens": {"input": 10, "output": 5, "reasoning": 2, "cache": {"read": 100, "write": 7}},
        "cost": 0.01,
        "model": {"id": "m"},
    }
    con.execute(
        "insert into session_message values (?, 'compaction', ?, ?)",
        ("ses_test", 1000, json.dumps(payload)),
    )
    con.commit()
    con.close()

    result = module.compaction_message(db, "ses_test", 1000)

    assert result is not None
    assert result["summary_chars"] == 50
    assert result["input"] == 10
    assert result["cache_read"] == 100
    assert result["cost"] == 0.01


def test_compaction_message_join_after_long_summary(tmp_path):
    """Событие пишется до summary: запись может появиться через минуты."""
    module = _load()
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table session_message(session_id text, type text, time_created integer, data text)"
    )
    payload = {
        "summary": "x" * 70,
        "tokens": {"input": 1, "output": 2, "cache": {"read": 3}},
        "cost": 0.0,
        "model": {"id": "m"},
    }
    con.execute(
        "insert into session_message values (?, 'compaction', ?, ?)",
        ("ses_test", 1000 + 185_000, json.dumps(payload)),
    )
    con.commit()
    con.close()

    result = module.compaction_message(db, "ses_test", 1000)

    assert result is not None
    assert result["summary_chars"] == 70


def test_event_summary_chars_uses_fallback_message():
    module = _load()
    event = {
        "summary_chars": 0,
        "fallback": "tiny_pack",
        "message": {"summary_chars": 6076},
    }
    assert module.event_summary_chars(event) == 6076
    assert module.event_summary_chars({"summary_chars": 1234}) == 1234
    assert module.event_summary_chars({"summary_chars": 0}) == 0
