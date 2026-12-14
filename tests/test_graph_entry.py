from __future__ import annotations

from types import SimpleNamespace

from aiplat.codeintel import CodeIndexRepository, CodeIntel, PythonAdapter
from aiplat.mcp_server import _callees, _callers, _trace

SOURCE = """\
class TrackCard:
    pass


class TrackCardList:
    pass


class A:
    def save(self, value):
        return value


class B:
    def save(self, value):
        return value


def helper():
    return 1


def run():
    return helper()
"""

HELPER_LINE = 19


def _prepare(tmp_path, repo):
    root = tmp_path / "graph-entry"
    (root / "src").mkdir(parents=True)
    (root / "src" / "demo.py").write_text(SOURCE, encoding="utf-8")
    project = repo.create_project("graph-entry", str(root))
    payload = PythonAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)
    intel = CodeIntel(repo.db)
    service = SimpleNamespace(intel=intel, project=SimpleNamespace(id=project.id))
    return root, project, intel, service


def test_callers_accepts_name(tmp_path, repo):
    _, project, _, service = _prepare(tmp_path, repo)

    result = _callers(service, "", 20, "helper")

    assert result["match"] == "name"
    assert result["symbol"] == "demo.helper"
    assert [item["caller"] for item in result["callers"]] == ["demo.run"]
    assert result["unresolved_references"] == 0
    assert result["total"] == 1
    assert result["truncated"] is False


def test_callers_keeps_symbol_id_path(tmp_path, repo):
    _, project, _, service = _prepare(tmp_path, repo)

    result = _callers(service, "demo.helper", 20)

    assert result["match"] == "id"
    assert result["count"] == 1


def test_callers_returns_candidates_for_ambiguous_name(tmp_path, repo):
    _, _, _, service = _prepare(tmp_path, repo)

    result = _callers(service, "", 20, "save")

    assert result["match"] == "ambiguous"
    assert result["count"] == 0
    assert {item["name"] for item in result["candidates"]} == {"save"}
    assert len(result["candidates"]) == 2


def test_callers_accepts_file_and_line(tmp_path, repo):
    _, _, _, service = _prepare(tmp_path, repo)

    result = _callers(service, "", 20, f"src/demo.py:{HELPER_LINE}")

    assert result["match"] == "position"
    assert result["symbol"] == "demo.helper"
    assert result["count"] == 1


def test_trace_accepts_name(tmp_path, repo):
    _, _, _, service = _prepare(tmp_path, repo)

    result = _trace(service, "", "callees", 2, 10, "run")

    assert result["match"] == "name"
    assert result["root"] == "demo.run"
    assert "demo.helper" in {node["id"] for node in result["nodes"]}


def test_find_symbol_splits_camel_and_snake_case(tmp_path, repo):
    _, project, intel, _ = _prepare(tmp_path, repo)

    assert intel.find_symbol(project.id, "track card")[0]["name"] == "TrackCard"
    assert intel.find_symbol(project.id, "TRACK_CARD")[0]["name"] == "TrackCard"
    assert intel.find_symbol(project.id, "helper")[0]["id"] == "demo.helper"
    assert intel.find_symbol(project.id, "no-such-symbol") == []


def test_callees_reports_summary(tmp_path, repo):
    _, _, _, service = _prepare(tmp_path, repo)

    result = _callees(service, "", 20, "run")

    assert result["match"] == "name"
    assert result["summary"]["exact"] == 1
    assert result["summary"]["external"] == 0


def test_callers_returns_file_candidates_for_bare_path(tmp_path, repo):
    _, _, _, service = _prepare(tmp_path, repo)

    result = _callers(service, "", 20, "src/demo.py")

    assert result["match"] == "file"
    assert result["count"] == 0
    names = {item["name"] for item in result["candidates"]}
    assert {"TrackCard", "demo"} <= names


def test_file_reference_prefers_symbol_matching_file_name(tmp_path, repo):
    root = tmp_path / "file-ref"
    (root / "src").mkdir(parents=True)
    (root / "src" / "widget.py").write_text(
        "def helper():\n    return 1\n\n\nclass Widget:\n    pass\n",
        encoding="utf-8",
    )
    project = repo.create_project("file-ref", str(root))
    CodeIndexRepository(repo.db).replace(project.id, PythonAdapter().index(root))
    intel = CodeIntel(repo.db)

    resolved = intel.resolve_reference(project.id, "src/widget.py")

    assert resolved["match"] == "file"
    assert resolved["file"] == "src/widget.py"
    assert resolved["candidates"][0]["name"] == "Widget"
    assert "helper" in {item["name"] for item in resolved["candidates"]}
