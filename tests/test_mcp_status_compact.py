from __future__ import annotations

from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from aiplat.mcp_server import _call, _compact_changes, _compact_index


def test_compact_index_replaces_full_classpath() -> None:
    index = {
        "indexed": True,
        "files": 10,
        "classpath": [f"/deps/lib-{number}.jar" for number in range(12)],
    }

    compact = _compact_index(index, full=False)

    assert "classpath" not in compact
    assert compact["classpath_count"] == 12
    assert compact["classpath_sample"] == index["classpath"][:8]
    assert compact["classpath_truncated"] is True


def test_compact_index_full_keeps_everything() -> None:
    index = {"classpath": ["/deps/a.jar"]}
    assert _compact_index(index, full=True) is index


def test_compact_changes_keeps_stale_and_counts() -> None:
    changes = {
        "stale": True,
        "changed": ["a.py", "b.py"],
        "deleted": [],
        "added": ["c.py"],
    }

    compact = _compact_changes(changes, full=False)

    assert compact["stale"] is True
    assert compact["changed"] == 2
    assert compact["added"] == 1
    assert compact["sample"] == {"changed": ["a.py", "b.py"], "added": ["c.py"]}


def test_domain_error_is_not_tool_error(tmp_path: Path) -> None:
    def action(_service):
        raise KeyError("знание не найдено")

    payload = _call(
        str(tmp_path),
        action,
        create=True,
        init_db=True,
    )

    assert payload["ok"] is False
    assert payload["error"] == "знание не найдено"
    assert payload["error_code"] == "not_found"


def test_unexpected_error_is_tool_error(tmp_path: Path) -> None:
    def action(_service):
        raise TypeError("boom")

    with pytest.raises(ToolError, match="TypeError: boom"):
        _call(
            str(tmp_path),
            action,
            create=True,
            init_db=True,
        )


def test_adapter_unavailable_is_tool_error(tmp_path: Path) -> None:
    from aiplat.codeintel import AdapterUnavailable

    def action(_service):
        raise AdapterUnavailable("нет JDK")

    with pytest.raises(ToolError, match="нет JDK"):
        _call(
            str(tmp_path),
            action,
            create=True,
            init_db=True,
        )
