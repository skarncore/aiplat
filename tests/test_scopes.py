from __future__ import annotations

from types import SimpleNamespace

import pytest

from aiplat.codeintel import CodeIndexRepository, CodeIntel, PythonAdapter
from aiplat.mcp_server import _callers

APP = """\
def helper():
    return 1


def run():
    return helper()
"""

TEST = """\
from app import helper


def test_run():
    return helper()


def test_via_service():
    return svc.helper()
"""

DOCS = """\
from app import helper


def demo():
    return helper()
"""


def _prepare(tmp_path, repo):
    root = tmp_path / "scopes"
    for name, source in (("src", APP), ("tests", TEST), ("docs", DOCS)):
        directory = root / name
        directory.mkdir(parents=True)
        filename = "test_app.py" if name == "tests" else "sample.py" if name == "docs" else "app.py"
        (directory / filename).write_text(source, encoding="utf-8")
    project = repo.create_project("scopes", str(root))
    payload = PythonAdapter().index(root, source_roots=["src", "tests", "docs"])
    CodeIndexRepository(repo.db).replace(project.id, payload)
    intel = CodeIntel(repo.db)
    return project, intel


def test_callers_default_to_all_scopes(tmp_path, repo):
    project, intel = _prepare(tmp_path, repo)

    callers = intel.callers(project.id, "app.helper")

    assert len(callers) == 3
    assert intel.scope_counts(project.id, "app.helper", "in") == {
        "prod": 1,
        "test": 1,
        "docs": 1,
    }


def test_callers_filter_by_scope(tmp_path, repo):
    project, intel = _prepare(tmp_path, repo)

    test_callers = intel.callers(project.id, "app.helper", scope="test")
    prod_callers = intel.callers(project.id, "app.helper", scope="prod")
    docs_callers = intel.callers(project.id, "app.helper", scope="docs")

    assert [item["file"] for item in test_callers] == ["tests/test_app.py"]
    assert [item["file"] for item in prod_callers] == ["src/app.py"]
    assert [item["file"] for item in docs_callers] == ["docs/sample.py"]


def test_invalid_scope_is_rejected(tmp_path, repo):
    project, intel = _prepare(tmp_path, repo)

    with pytest.raises(ValueError):
        intel.callers(project.id, "app.helper", scope="unknown")


def test_unresolved_references_respect_scope(tmp_path, repo):
    project, intel = _prepare(tmp_path, repo)

    test_refs = intel.unresolved_references(project.id, "app.helper", scope="test")
    prod_refs = intel.unresolved_references(project.id, "app.helper", scope="prod")

    assert test_refs["count"] == 1
    assert test_refs["scopes"] == {"prod": 0, "test": 1, "docs": 0}
    assert prod_refs["count"] == 0
    assert prod_refs["scopes"] == {"prod": 0, "test": 1, "docs": 0}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/app.py", "prod"),
        ("src/protest_handler.py", "prod"),
        ("src/contest.py", "prod"),
        ("src/my_test_helper.py", "prod"),
        ("src/inspect/runner.py", "prod"),
        ("src/test_helper.py", "test"),
        ("src/foo_test.py", "test"),
        ("src/foo.test.ts", "test"),
        ("src/foo.spec.ts", "test"),
        ("src/__tests__/helper.py", "test"),
        ("spec/helper.py", "test"),
        ("tests/test_app.py", "test"),
        ("docs/demo.py", "docs"),
    ],
)
def test_scope_sql_respects_segment_boundaries(db, path, expected):
    from aiplat.codeintel.queries import _scope_sql

    row = db.conn.execute(
        f"SELECT {_scope_sql('p')} AS scope FROM (SELECT ? AS p)", (path,)
    ).fetchone()
    assert row["scope"] == expected


def test_mcp_response_keeps_scope_counts(tmp_path, repo):
    project, intel = _prepare(tmp_path, repo)
    service = SimpleNamespace(intel=intel, project=SimpleNamespace(id=project.id))

    result = _callers(service, "", 20, "helper", scope="test")

    assert result["scope"] == "test"
    assert result["count"] == 1
    assert result["total"] == 1
    assert result["scopes"] == {"prod": 1, "test": 1, "docs": 1}
    assert result["unresolved_references"] == 1
    assert result["unresolved_scopes"] == {"prod": 0, "test": 1, "docs": 0}
