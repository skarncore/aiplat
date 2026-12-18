from __future__ import annotations

import json
import shutil
from pathlib import Path

from aiplat import (
    CONFIRMED,
    HYPOTHESIS,
    ContextRepository,
    Database,
    Plan,
    SqliteMemory,
    StepSpec,
    TaskRepository,
    TaskStatus,
    build_pack,
)
from aiplat.cli import main
from aiplat.codeintel import CodeIntel, reindex_project

FIXTURES = Path(__file__).parent / "fixtures"


def _prepare(tmp_path):
    root = tmp_path / "ctx"
    shutil.copytree(FIXTURES / "python-mini", root)
    db = Database(root / ".aiplat" / "state.db")
    repo = TaskRepository(db)
    project = repo.create_project("ctx", str(root))
    reindex_project(db, project.id, root)
    return root, db, repo, project


def _task(repo, project, state="pending"):
    task = repo.create_task(
        project.id,
        "Проверить context pack",
        Plan((StepSpec(id="work", title="Работа"),)),
        acceptance="Пакет содержит всё нужное",
    )
    if state == "running":
        repo.set_task_status(task.id, TaskStatus.RUNNING)
    return task


def test_context_pack_collects_must_decisions_files_and_symbols(tmp_path):
    root, db, repo, project = _prepare(tmp_path)
    task = _task(repo, project, "running")
    memory = SqliteMemory(db)
    decision = memory.add(
        project.id,
        "D-001: используем SQLite",
        kind="decision",
        status=CONFIRMED,
        source_ref="docs/DECISIONS.md#d-001",
        meta={"decision_id": "D-001"},
    )
    memory.add(
        project.id,
        "Не хранить секреты в памяти",
        kind="constraint",
        status=CONFIRMED,
        source_ref="AGENTS.md",
    )
    question = memory.add(
        project.id,
        "Почему exact rate низкий?",
        kind="question",
        status=HYPOTHESIS,
        source_ref="docs/analysis/context.md",
    )
    intel = CodeIntel(db)
    symbols = intel.file_symbols(project.id, "pkg/service.py", limit=1)
    assert symbols
    context = ContextRepository(db)
    context.add_item(
        project.id, "file", "pkg/service.py", session_id="s1", summary="читали"
    )
    context.add_item(
        project.id, "symbol", symbols[0]["id"], session_id="s1"
    )
    context.add_item(
        project.id, "test", "tests/test_service.py", session_id="s1"
    )
    context.add_item(
        project.id, "note", "s1", session_id="s1", summary="проверить роли"
    )

    pack = build_pack(
        db,
        project.id,
        session_id="s1",
        task_id=task.id,
        budget_tokens=4000,
    )

    assert pack["must"]["task"]["id"] == task.id
    assert pack["must"]["task"]["acceptance"] == "Пакет содержит всё нужное"
    assert pack["must"]["task"]["open_steps"][0]["id"].endswith(":work")
    assert pack["must"]["constraints"][0]["statement"].startswith("Не хранить")
    assert pack["must"]["open_questions"][0]["id"] == question.id
    assert pack["decisions"][0]["id"] == decision.id
    assert pack["decisions"][0]["decision_id"] == "D-001"
    assert pack["files"][0]["path"] == "pkg/service.py"
    assert pack["files"][0]["symbols"]
    assert any(item["id"] == symbols[0]["id"] for item in pack["symbols"])
    assert pack["tests"] == ["tests/test_service.py"]
    assert pack["notes"] == ["проверить роли"]
    assert pack["gaps"] == []
    assert pack["quality"] == {"degraded": False, "reasons": []}
    assert pack["budget"]["estimated_tokens"] <= 4000
    db.close()


def test_context_pack_budget_keeps_must_and_reports_gap(tmp_path):
    root, db, repo, project = _prepare(tmp_path)
    task = repo.create_task(
        project.id,
        "Проверить бюджет",
        Plan((StepSpec(id="work", title="Работа"),)),
        acceptance="Очень длинная приёмка: " + ("x" * 2000),
    )
    pack = build_pack(db, project.id, task_id=task.id, budget_tokens=50)

    assert pack["must"]["task"]["id"] == task.id
    assert any("must_exceeds_budget" in gap for gap in pack["gaps"])
    assert pack["quality"]["degraded"] is True
    assert "must_exceeds_budget" in pack["quality"]["reasons"]
    assert pack["budget"]["limit_tokens"] == 100  # минимальный бюджет
    db.close()


def test_context_cli_note_checkpoint_pack(tmp_path, capsys):
    root, db, repo, project = _prepare(tmp_path)
    task = _task(repo, project)
    db.close()

    assert (
        main(
            [
                "--root",
                str(root),
                "context",
                "note",
                "--session",
                "s1",
                "--kind",
                "file",
                "--ref",
                "pkg/service.py",
            ]
        )
        == 0
    )
    note = json.loads(capsys.readouterr().out)
    assert note["kind"] == "file"

    assert (
        main(
            [
                "--root",
                str(root),
                "context",
                "checkpoint",
                "--session",
                "s1",
                "--task",
                task.id,
                "--summary",
                "перед компакцией",
                "--state",
                '{"next":"проверить тесты"}',
            ]
        )
        == 0
    )
    checkpoint = json.loads(capsys.readouterr().out)
    assert checkpoint["summary"] == "перед компакцией"
    assert checkpoint["state"]["next"] == "проверить тесты"

    assert (
        main(
            [
                "--root",
                str(root),
                "context",
                "pack",
                "--session",
                "s1",
                "--task",
                task.id,
                "--budget",
                "2000",
            ]
        )
        == 0
    )
    pack = json.loads(capsys.readouterr().out)
    assert pack["must"]["task"]["id"] == task.id
    assert pack["files"][0]["path"] == "pkg/service.py"


def test_schema_creates_context_tables_on_reopen(tmp_path):
    path = tmp_path / "old.db"
    first = Database(path)
    first.conn.execute("DROP TABLE context_items")
    first.conn.execute("DROP TABLE context_checkpoints")
    first.close()

    reopened = Database(path)
    try:
        names = {
            row[0]
            for row in reopened.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"context_items", "context_checkpoints"} <= names
        version = reopened.conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        assert version["value"] == "6"
    finally:
        reopened.close()


def test_context_pack_query_pulls_symbols_and_files(tmp_path):
    root, db, repo, project = _prepare(tmp_path)
    pack = build_pack(db, project.id, query="Service", budget_tokens=4000)

    assert any(item["path"] == "pkg/service.py" for item in pack["files"])
    assert any("Service" in item["name"] for item in pack["symbols"])
    db.close()


def test_context_pack_skips_missing_files_and_reports_gap(tmp_path):
    root, db, repo, project = _prepare(tmp_path)
    ContextRepository(db).add_item(
        project.id, "file", "pkg/deleted.py", session_id="s1"
    )
    pack = build_pack(db, project.id, session_id="s1", budget_tokens=2000)

    assert all(item["path"] != "pkg/deleted.py" for item in pack["files"])
    assert any("устаревший journal" in gap for gap in pack["gaps"])
    db.close()


def test_context_pack_uses_internal_resolution_for_gaps(tmp_path):
    root = tmp_path / "ext-pack"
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
    db = Database(root / ".aiplat" / "state.db")
    try:
        project = TaskRepository(db).create_project("ext-pack", str(root))
        reindex_project(db, project.id, root)

        pack = build_pack(db, project.id, query="run", budget_tokens=4000)

        project_view = pack["must"]["project"]
        assert project_view["resolution_rate"] == 0.2
        assert project_view["internal_resolution_rate"] == 0.5
        assert not any("низкий resolution_rate" in gap for gap in pack["gaps"])
    finally:
        db.close()
