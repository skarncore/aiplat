from __future__ import annotations

import threading
import time

import pytest

from aiplat import Engine, Plan, StepSpec, StepStatus, TaskStatus


def _plan(**kinds) -> Plan:
    return Plan(tuple(StepSpec(name, name, kind=kind) for name, kind in kinds.items()))


def test_runs_steps_in_dependency_order(repo, project, db):
    order: list[str] = []

    def handler(context):
        order.append(context.step.title)
        return {"ok": True}

    plan = Plan(
        (
            StepSpec("a", "a", kind="ok"),
            StepSpec("b", "b", kind="ok", depends_on=("a",)),
            StepSpec("c", "c", kind="ok", depends_on=("b",)),
        )
    )
    task = repo.create_task(project.id, "проверить порядок", plan)
    result = Engine(db, {"ok": handler}).run(task.id)

    assert result.status is TaskStatus.DONE
    assert order == ["a", "b", "c"]
    assert all(step.status is StepStatus.DONE for step in repo.get_steps(task.id))
    assert repo.latest_checkpoint(task.id) is not None
    assert {event.type for event in repo.list_events(task.id)} >= {
        "task_created",
        "task_started",
        "step_done",
        "task_done",
    }


def test_retry_limit_stops_task(repo, project, db):
    calls = {"count": 0}

    def boom(context):
        calls["count"] += 1
        raise ValueError("сеть недоступна")

    plan = Plan(
        (
            StepSpec("a", "a", kind="boom", max_attempts=2),
            StepSpec("b", "b", kind="boom", depends_on=("a",)),
        )
    )
    task = repo.create_task(project.id, "сломать", plan)
    result = Engine(db, {"boom": boom}).run(task.id)

    steps = {step.title: step for step in repo.get_steps(task.id)}
    assert result.status is TaskStatus.FAILED
    assert calls["count"] == 2
    assert steps["a"].attempts == 2
    assert steps["a"].status is StepStatus.FAILED
    assert "ValueError" in (steps["a"].error or "")
    assert steps["b"].status is StepStatus.BLOCKED
    assert "провален" in (result.error or "")


def test_resume_after_crash_does_not_repeat_done_steps(repo, project, db, tmp_path):
    markers = tmp_path / "markers"
    markers.mkdir()

    def handler(context):
        path = markers / context.step.title
        with path.open("a", encoding="utf-8") as handle:
            handle.write("x")
        if context.step.title == "crash" and not (markers / "crashed").exists():
            (markers / "crashed").touch()
            raise KeyboardInterrupt
        return {"ok": True}

    plan = Plan(
        (
            StepSpec("a", "a", kind="default"),
            StepSpec("crash", "crash", kind="default", depends_on=("a",)),
            StepSpec("b", "b", kind="default", depends_on=("crash",)),
        )
    )
    task = repo.create_task(project.id, "пережить падение", plan)
    engine = Engine(db, {"default": handler})

    with pytest.raises(KeyboardInterrupt):
        engine.run(task.id)

    interrupted = {step.title: step for step in repo.get_steps(task.id)}
    assert interrupted["a"].status is StepStatus.DONE
    assert interrupted["crash"].status is StepStatus.RUNNING
    assert interrupted["b"].status is StepStatus.PENDING

    result = engine.run(task.id)

    assert result.status is TaskStatus.DONE
    assert (markers / "a").read_text(encoding="utf-8") == "x"  # шаг не выполнялся повторно
    assert (markers / "crash").read_text(encoding="utf-8") == "xx"  # попытка повторена
    assert (markers / "b").read_text(encoding="utf-8") == "x"
    assert any(event.type == "task_recovered" for event in repo.list_events(task.id))


def test_unknown_step_kind_fails_task(repo, project, db):
    plan = Plan((StepSpec("a", "a", kind="mystery"),))
    task = repo.create_task(project.id, "неизвестный шаг", plan)
    result = Engine(db, {}).run(task.id)

    assert result.status is TaskStatus.FAILED
    assert "нет обработчика" in (result.error or "")


def test_task_cannot_run_in_foreign_project(repo, project, db, tmp_path):
    plan = Plan((StepSpec("a", "a"),))
    task = repo.create_task(project.id, "изоляция", plan)
    other = repo.create_project("other", str(tmp_path / "other"))

    with pytest.raises(PermissionError):
        Engine(db, {"default": lambda context: {}}).run(task.id, project_id=other.id)


def test_deadlock_is_detected(repo, project, db):
    def boom(context):
        raise RuntimeError("не выйдет")

    plan = Plan(
        (
            StepSpec("a", "a", kind="boom", max_attempts=1),
            StepSpec("b", "b", kind="default", depends_on=("a",)),
        )
    )
    task = repo.create_task(project.id, "тупик", plan)
    result = Engine(db, {"boom": boom}).run(task.id)

    assert result.status is TaskStatus.FAILED
    assert repo.get_steps(task.id)[1].status is StepStatus.BLOCKED


def test_failed_task_is_not_rerun_silently(repo, project, db):
    calls = {"count": 0}

    def boom(context):
        calls["count"] += 1
        raise RuntimeError("сломалось")

    plan = Plan((StepSpec("a", "a", kind="boom", max_attempts=1),))
    task = repo.create_task(project.id, "провал", plan)
    engine = Engine(db, {"boom": boom})

    first = engine.run(task.id)
    second = engine.run(task.id)

    assert first.status is TaskStatus.FAILED
    assert second.status is TaskStatus.FAILED
    assert second.error == first.error
    assert calls["count"] == 1
    assert repo.get_steps(task.id)[0].attempts == 1


def test_step_budget_is_enforced(repo, project, db):
    plan = Plan(tuple(StepSpec(f"s{i}", f"s{i}") for i in range(5)))
    task = repo.create_task(project.id, "бюджет", plan, max_total_steps=2)
    result = Engine(db, {"default": lambda context: {}}).run(task.id)

    assert result.status is TaskStatus.FAILED
    assert "лимит" in (result.error or "")


def test_parallel_steps_overlap_and_respect_limit(repo, project, db, tmp_path):
    lock = threading.Lock()
    active = 0
    peak = 0
    delay = 0.25

    def slow(context):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(delay)
        with lock:
            active -= 1

        path = tmp_path / f"{context.step.title}.txt"
        path.write_text("готово", encoding="utf-8")
        # Запись в БД из рабочего потока: транзакции должны сериализоваться.
        context.artifact(path)
        return {"ok": True}

    plan = Plan(tuple(StepSpec(f"s{i}", f"s{i}", kind="slow") for i in range(4)))
    task = repo.create_task(project.id, "параллельность", plan)
    started = time.monotonic()
    result = Engine(db, {"slow": slow}, max_parallel=2).run(task.id)
    elapsed = time.monotonic() - started

    assert result.status is TaskStatus.DONE
    assert peak == 2  # лимит соблюдён и перекрытие реально
    assert elapsed < 4 * delay * 0.85  # последовательно было бы ~1.0 с
    assert len(repo.list_artifacts(task.id)) == 4


def test_default_engine_executes_serially(repo, project, db):
    lock = threading.Lock()
    active = 0
    peak = 0

    def step(context):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return {"ok": True}

    plan = Plan(tuple(StepSpec(f"s{i}", f"s{i}", kind="step") for i in range(3)))
    task = repo.create_task(project.id, "последовательно", plan)
    result = Engine(db, {"step": step}).run(task.id)

    assert result.status is TaskStatus.DONE
    assert peak == 1


def test_db_conn_waits_for_foreign_transaction(db):
    started = threading.Event()
    release = threading.Event()
    reader_started = threading.Event()
    reader_done = threading.Event()
    observed = {}

    def writer():
        with db.transaction() as cur:
            cur.execute(
                "INSERT INTO schema_meta(key, value) VALUES ('lock_probe', '1') "
                "ON CONFLICT(key) DO UPDATE SET value = '1'"
            )
            started.set()
            release.wait(2)

    def reader():
        reader_started.set()
        row = db.conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'lock_probe'"
        ).fetchone()
        observed["value"] = None if row is None else row["value"]
        reader_done.set()

    writer_thread = threading.Thread(target=writer)
    writer_thread.start()
    try:
        assert started.wait(2)
        reader_thread = threading.Thread(target=reader)
        reader_thread.start()
        assert reader_started.wait(2)
        # Пока транзакция не завершена, прямой запрос через conn ждёт блокировку.
        assert not reader_done.wait(0.05)
        release.set()
        writer_thread.join(2)
        reader_thread.join(2)
        assert observed["value"] == "1"
    finally:
        release.set()
        writer_thread.join(2)
