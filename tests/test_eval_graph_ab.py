"""Тесты A/B-прогона графа кода."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "eval_graph_ab.py"


def _load():
    spec = importlib.util.spec_from_file_location("eval_graph_ab", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_project_config_graph_enables_graph_tools():
    module = _load()
    cfg = module.project_config("graph")
    servers = cfg["mcp"]["servers"]
    assert servers["aiplat"]["environment"]["AIPLAT_TOOLS"] == "all"
    assert servers["aiplat-graph"]["environment"]["AIPLAT_TOOLS"] == "graph"
    assert not servers["aiplat-graph"].get("disabled", False)
    assert servers["aiplat-graph"]["codemode"] is False
    json.dumps(cfg)


def test_project_config_base_disables_graph_tools():
    module = _load()
    cfg = module.project_config("base")
    servers = cfg["mcp"]["servers"]
    assert servers["aiplat"]["environment"]["AIPLAT_TOOLS"] == "base"
    assert servers["aiplat-graph"]["disabled"] is True


def test_project_config_rejects_unknown_condition():
    module = _load()
    try:
        module.project_config("unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("ожидалась ValueError")


def test_graph_call_skips_info_tools():
    module = _load()
    assert module.is_graph_call("aiplat-graph_code_find_symbol") is True
    assert module.is_graph_call("execute:code_symbol_context") is True
    assert module.is_graph_call("aiplat-graph_code_index_status") is False
    assert module.is_graph_call("execute:code_project_info") is False
    assert module.is_graph_call("read") is False


def test_aggregate_and_summary():
    module = _load()
    results = [
        {
            "task": "task01",
            "condition": "graph",
            "accepted": True,
            "seconds": 10.0,
            "tokens": {
                "prompt_total": 1000,
                "input": 500,
                "output": 20,
                "reasoning": 10,
                "cache_read": 490,
                "cache_write": 0,
            },
            "assistant_messages": 4,
            "tool_calls": 5,
            "tools": {"read": 1, "grep": 0, "shell": 2},
            "graph_calls": 2,
            "graph_errors": 0,
        },
        {
            "task": "task01",
            "condition": "base",
            "accepted": True,
            "seconds": 12.0,
            "tokens": {
                "prompt_total": 1200,
                "input": 600,
                "output": 20,
                "reasoning": 10,
                "cache_read": 590,
                "cache_write": 0,
            },
            "assistant_messages": 6,
            "tool_calls": 7,
            "tools": {"read": 3, "grep": 2, "shell": 2},
            "graph_calls": 0,
            "graph_errors": 0,
        },
    ]

    summary = module.aggregate(results)
    assert summary["graph"]["accepted"] == 1
    assert summary["graph"]["prompt_total"] == 1000
    assert summary["base"]["steps"] == 6.0

    text = module.render_summary(results)
    assert "quality_gate" in text
    assert "volume_gate" in text
    assert "task01" in text
