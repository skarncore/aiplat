from __future__ import annotations

import json

import pytest

from aiplat.cli import main
from aiplat.models import Plan, StepSpec, TaskStatus
from aiplat.orchestrator import Engine
from aiplat.storage import Database
from aiplat.tasks import TaskRepository


def _make_task(repo, project, steps=("a", "b"), *, max_attempts=None):
    plan = Plan(
        tuple(
            StepSpec(id=step, title=step, max_attempts=max_attempts)
            for step in steps
        )
    )
    return repo.create_task(
        project.id,
        "Проверить результат",
        plan,
        acceptance="Результат записан",
    )


def test_result_history_and_validation(repo, project):
    task = _make_task(repo, project, ("a",))

    first = repo.add_result(
        task.id,
        "первый итог",
        result={"files": 1},
        acceptance_met=True,
        acceptance_note="ок",
    )
    second = repo.add_result(task.id, "второй итог", result={"files": 2})

    assert repo.latest_result(task.id).id == second.id
    assert [item.summary for item in repo.list_results(task.id)] == [
        "второй итог",
        "первый итог",
    ]
    assert repo.results_count(task.id) == 2
    assert first.acceptance_met is True
    assert second.acceptance_met is None

    with pytest.raises(ValueError):
        repo.add_result(task.id, "  ")
    with pytest.raises(ValueError):
        repo.add_result(task.id, "итог", result=["not", "a", "dict"])
    with pytest.raises(ValueError):
        repo.add_result(task.id, "итог", acceptance_met="yes")
    with pytest.raises(ValueError):
        repo.add_result(task.id, "итог", outcome="unknown")


def test_result_is_isolated_by_project(repo, project, tmp_path):
    task = _make_task(repo, project, ("a",))
    other = repo.create_project("other", str(tmp_path / "other"))

    with pytest.raises(PermissionError):
        repo.add_result(task.id, "чужой", project_id=other.id)


def test_complete_task_requires_terminal_steps(repo, project):
    task = _make_task(repo, project)
    engine = Engine(repo.db)

    engine.begin(task.id, f"{task.id}:a")
    engine.complete(task.id, f"{task.id}:a", {"ok": True})

    with pytest.raises(RuntimeError, match="не все шаги"):
        engine.complete_task(task.id, "рано")

    engine.begin(task.id, f"{task.id}:b")
    engine.complete(task.id, f"{task.id}:b", {"ok": True})

    assert repo.get_task(task.id).status is TaskStatus.DONE
    assert repo.latest_result(task.id) is None

    engine.complete_task(
        task.id,
        "Работа выполнена",
        {"files": 2},
        acceptance_met=True,
    )

    done = repo.get_task(task.id)
    latest = repo.latest_result(task.id)
    assert done.status is TaskStatus.DONE
    assert latest.summary == "Работа выполнена"
    assert latest.result == {"files": 2}
    assert latest.acceptance_met is True
    assert repo.results_count(task.id) == 1


def test_complete_task_after_done_adds_revision(repo, project):
    task = _make_task(repo, project, ("a",))
    repo.set_task_status(task.id, TaskStatus.DONE)
    engine = Engine(repo.db)

    engine.complete_task(task.id, "первый", {"n": 1}, acceptance_met=False)
    engine.complete_task(task.id, "второй", {"n": 2}, acceptance_met=True)

    assert repo.get_task(task.id).status is TaskStatus.DONE
    assert [item.summary for item in repo.list_results(task.id)] == [
        "второй",
        "первый",
    ]


def test_cancel_and_fail_record_results(repo, project):
    cancelled = _make_task(repo, project, ("a",))
    engine = Engine(repo.db)
    engine.cancel(cancelled.id, "передумали")
    result = repo.latest_result(cancelled.id)
    assert result.outcome == "cancelled"
    assert result.summary == "передумали"
    assert result.acceptance_met is False
    assert result.source == "engine"

    failed = _make_task(repo, project, ("x",), max_attempts=1)
    engine.begin(failed.id, f"{failed.id}:x")
    engine.fail(failed.id, f"{failed.id}:x", "сломалось")
    result = repo.latest_result(failed.id)
    assert result.outcome == "failed"
    assert "сломалось" in result.summary
    assert result.acceptance_met is False


def test_cli_task_complete_result_and_backfill(tmp_path, capsys):
    root = tmp_path / "cli"
    root.mkdir()
    db = Database(root / ".aiplat" / "state.db")
    repo = TaskRepository(db)
    project = repo.create_project("cli", str(root))
    task = _make_task(repo, project, ("a",))
    repo.set_task_status(task.id, TaskStatus.DONE)
    db.close()

    assert (
        main(
            [
                "--root",
                str(root),
                "task",
                "complete",
                task.id,
                "--summary",
                "Итог из CLI",
                "--acceptance",
                "yes",
            ]
        )
        == 0
    )
    completed = json.loads(capsys.readouterr().out)
    assert completed["task"]["status"] == "done"
    assert completed["result"]["summary"] == "Итог из CLI"
    assert completed["result"]["acceptance_met"] is True

    assert main(["--root", str(root), "task", "result", task.id]) == 0
    latest = json.loads(capsys.readouterr().out)
    assert latest["result"]["summary"] == "Итог из CLI"
    assert latest["total"] == 1

    db = Database(root / ".aiplat" / "state.db")
    repo = TaskRepository(db)
    legacy = _make_task(repo, project, ("b",))
    repo.set_task_status(legacy.id, TaskStatus.CANCELLED)
    db.close()

    assert (
        main(["--root", str(root), "task", "backfill-results", "--dry-run"]) == 0
    )
    dry = json.loads(capsys.readouterr().out)
    assert dry["count"] == 1

    assert main(["--root", str(root), "task", "backfill-results"]) == 0
    assert json.loads(capsys.readouterr().out)["backfilled"] == 1

    assert main(["--root", str(root), "task", "result", legacy.id]) == 0
    backfilled = json.loads(capsys.readouterr().out)
    assert backfilled["result"]["source"] == "backfill"
    assert backfilled["result"]["outcome"] == "cancelled"


def test_schema_creates_task_results_on_reopen(tmp_path):
    path = tmp_path / "old.db"
    first = Database(path)
    first.conn.execute("DROP TABLE task_results")
    first.close()

    reopened = Database(path)
    try:
        row = reopened.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'task_results'"
        ).fetchone()
        assert row is not None
        version = reopened.conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert version["value"] == "5"
    finally:
        reopened.close()
