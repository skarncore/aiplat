from __future__ import annotations

import json
from pathlib import Path

import pytest

from aiplat.cli import main
from aiplat.codeintel import CodeIndexRepository, JavaAdapter, PythonAdapter, reindex_project
from aiplat.codeintel.registry import count_sources, detect_language
from aiplat.memory import CONFIRMED, SqliteMemory
from aiplat.models import Plan, StepSpec
from aiplat.mcp_server import _coverage
from aiplat.storage import Database
from aiplat.tasks import TaskRepository

FIXTURE = Path(__file__).parent / "fixtures" / "java-mini"


def test_auto_switches_from_empty_java_to_python(tmp_path, repo):
    root = tmp_path / "switch"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    project = repo.create_project("switch", str(root))

    first = reindex_project(repo.db, project.id, root, language="java")
    assert first["language"] == "java"
    assert first["files"] == 0

    second = reindex_project(repo.db, project.id, root)
    assert second["language"] == "python"
    assert second["files"] == 1
    assert second["mode"] == "full"


def test_auto_keeps_java_when_java_dominates(tmp_path, repo):
    root = tmp_path / "polyglot"
    (root / "src" / "main" / "java" / "app").mkdir(parents=True)
    (root / "src" / "main" / "java" / "app" / "Main.java").write_text(
        "package app;\nclass Main {}\n", encoding="utf-8"
    )
    (root / "tool.py").write_text("x = 1\n", encoding="utf-8")
    project = repo.create_project("polyglot", str(root))

    first = reindex_project(repo.db, project.id, root)
    assert first["language"] == "java"

    again = reindex_project(repo.db, project.id, root)
    assert again["language"] == "java"


def test_docs_only_project_gets_docs_mode(tmp_path, repo):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "README.md").write_text("# Документ\n", encoding="utf-8")
    project = repo.create_project("docs", str(root))

    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "docs"
    assert result["language"] == "none"
    assert result["files"] == 0
    assert result["applicable"] is False
    assert result["coverage"] is None

    meta = CodeIndexRepository(repo.db).meta(project.id)
    assert meta is not None
    assert meta.extra["mode"] == "docs"


def test_docs_project_switches_to_code_when_sources_appear(tmp_path, repo):
    root = tmp_path / "grow"
    root.mkdir()
    project = repo.create_project("grow", str(root))

    assert reindex_project(repo.db, project.id, root)["mode"] == "docs"

    (root / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    result = reindex_project(repo.db, project.id, root)

    assert result["mode"] == "full"
    assert result["language"] == "python"
    assert result["files"] == 1


def test_kotlin_project_auto_indexes_as_code(tmp_path, repo):
    import shutil

    root = tmp_path / "kotlin-mini"
    shutil.copytree(Path(__file__).parent / "fixtures" / "kotlin-mini", root)
    project = repo.create_project("kotlin-mini", str(root))

    result = reindex_project(repo.db, project.id, root)

    assert result["language"] == "kotlin"
    assert result["files"] == 7
    assert result["mode"] == "full"
    assert result["index_mode"] == "code"
    assert result["applicable"] is True

    again = reindex_project(repo.db, project.id, root)
    assert again["language"] == "kotlin"
    assert again["mode"] == "noop"


def test_docs_project_switches_to_kotlin_and_needs_reindex(tmp_path, repo):
    from aiplat.mcp_server import _needs_reindex

    root = tmp_path / "grow-kotlin"
    root.mkdir()
    (root / "README.md").write_text("# Документ\n", encoding="utf-8")
    project = repo.create_project("grow-kotlin", str(root))

    assert reindex_project(repo.db, project.id, root)["mode"] == "docs"

    (root / "Main.kt").write_text("package demo\n\nfun main() {}\n", encoding="utf-8")
    status = {
        "indexed": True,
        "mode": "docs",
        "files": 0,
        "language": "none",
    }
    assert _needs_reindex(repo.db, project.id, root, status) is True

    result = reindex_project(repo.db, project.id, root)
    assert result["language"] == "kotlin"
    assert result["files"] == 1
    assert result["mode"] == "full"


def test_fixtures_are_not_counted_as_sources(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    fixtures = root / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    import shutil

    shutil.copytree(FIXTURE, fixtures / "java-mini")

    counts = count_sources(root)
    assert counts == {"cpp": 0, "java": 0, "kt": 0, "py": 1, "ts": 0}
    assert detect_language(root) == "python"
    assert JavaAdapter().index(root).files == []


def test_fixture_root_is_still_indexable(tmp_path):
    root = tmp_path / "project"
    fixtures = root / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    import shutil

    shutil.copytree(FIXTURE, fixtures / "java-mini")

    payload = JavaAdapter().index(fixtures / "java-mini")
    assert payload.files


def test_coverage_counts_new_files():
    assert _coverage({"files": 4}, {"added": ["a.py"]}) == 0.8
    assert _coverage({"files": 0}, {}) == 0.0
    assert _coverage({"mode": "docs", "files": 0}, {}) is None


def test_needs_reindex_switches_wrong_nonempty_language(tmp_path, repo):
    from aiplat.mcp_server import _needs_reindex

    root = tmp_path / "wrong"
    (root / "src").mkdir(parents=True)
    for index in range(5):
        (root / "src" / f"mod{index}.py").write_text(
            "def run():\n    return 1\n", encoding="utf-8"
        )
    (root / "Legacy.java").write_text("class Legacy {}\n", encoding="utf-8")
    project = repo.create_project("wrong", str(root))
    status = {
        "indexed": True,
        "mode": "code",
        "files": 10,
        "language": "java",
    }

    assert _needs_reindex(repo.db, project.id, root, status) is True


def test_cli_brief_reports_index_tasks_and_decisions(tmp_path, capsys):
    root = tmp_path / "brief"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")

    assert main(["--root", str(root), "index"]) == 0
    capsys.readouterr()

    db = Database(root / ".aiplat" / "state.db")
    repo = TaskRepository(db)
    project = repo.get_project_by_root(str(root))
    assert project is not None
    repo.create_task(
        project.id,
        "Проверить brief",
        Plan((StepSpec(id="s1", title="Шаг"),)),
    )
    SqliteMemory(db).add(
        project.id,
        "D-001: brief показывает решения",
        kind="decision",
        status=CONFIRMED,
        source_ref="docs/DECISIONS.md",
    )

    assert main(["--root", str(root), "brief"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["index"]["language"] == "python"
    assert payload["index"]["coverage"] == 1.0
    assert "resolution_rate" in payload["index"]
    assert "internal_resolution_rate" in payload["index"]
    assert payload["tasks"]["counts"] == {"pending": 1}
    assert payload["tasks"]["missing_results"] == 0
    assert payload["tasks"]["old_pending"] == 0
    assert payload["decisions"][0]["statement"].startswith("D-001")


def test_cli_brief_uses_internal_resolution_rate(tmp_path, capsys):
    root = tmp_path / "ext"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "local.py").write_text(
        "def helper():\n    return 1\n", encoding="utf-8"
    )
    (root / "pkg" / "app.py").write_text(
        "import os\n"
        "from uuid import uuid4\n"
        "from pkg.local import helper\n\n\n"
        "def run(obj):\n"
        "    helper()\n"
        "    obj.helper()\n"
        "    uuid4()\n"
        "    os.getenv('X')\n"
        "    print('x')\n"
        "    return 1\n",
        encoding="utf-8",
    )

    assert main(["--root", str(root), "index"]) == 0
    capsys.readouterr()
    assert main(["--root", str(root), "brief"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["index"]["resolution_rate"] == 0.2
    assert payload["index"]["internal_resolution_rate"] == 0.5
