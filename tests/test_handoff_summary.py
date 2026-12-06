"""Тесты сводки A/B handoff (scripts/eval_handoff_summary.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "eval_handoff_summary.py"


def _load():
    spec = importlib.util.spec_from_file_location("eval_handoff_summary", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _row(condition: str, *, accepted: bool, cache: int, inp: int = 0) -> dict:
    return {
        "task": "task01",
        "condition": condition,
        "accepted": accepted,
        "seconds": 1.0,
        "pack_tokens": 0,
        "tokens": {
            "input": inp,
            "cache_read": cache,
            "cache_write": 0,
            "output": 10,
            "reasoning": 5,
            "assistant_messages": 2,
        },
    }


def test_summarize_sums_and_normalizes():
    module = _load()
    total = module._summarize(
        [_row("baseline", accepted=True, cache=100, inp=10), _row("pack", accepted=True, cache=50, inp=5)]
    )

    assert total["runs"] == 2
    assert total["accepted"] == 2
    assert total["cache_read"] == 150
    assert total["prompt_total"] == 150 + 15
    assert total["cache_read_per_message"] == 150 / 4


def test_summarize_handles_no_messages():
    module = _load()
    row = _row("pack", accepted=False, cache=0)
    row["tokens"]["assistant_messages"] = 0

    total = module._summarize([row])

    assert total["cache_read_per_message"] == 0.0


def test_pct_handles_zero_base():
    module = _load()
    assert module._pct(0, 10) == "n/a"
    assert module._pct(100, 50) == "-50.0%"
