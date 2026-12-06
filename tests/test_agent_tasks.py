from __future__ import annotations

import pytest

from aiplat import Engine, Plan, StepSpec, StepStatus, TaskStatus


def _engine(db) -> Engine:
    return Engine(db)


def test_agent_drives_steps_and_finalizes(repo, project, db):
    plan = Plan(
        (
            StepSpec("a", "A"),
            StepSpec("b", "B", depends_on=("a",)),
        )
    )
    task = repo.create_task(project.id, "сделать", plan)
    engine = _engine(db)

    started = engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    assert started.status is StepStatus.RUNNING
    assert started.attempts == 1
    assert repo.get_task(task.id).status is TaskStatus.RUNNING

    # зависимый шаг ещё не готов
    with pytest.raises(RuntimeError, match="не готов"):
        engine.begin(task.id, f"{task.id}:b", project_id=project.id)

    engine.complete(task.id, f"{task.id}:a", {"ok": True}, project_id=project.id)
    steps = {step.id: step for step in repo.get_steps(task.id)}
    assert steps[f"{task.id}:a"].status is StepStatus.DONE
    assert steps[f"{task.id}:b"].status is StepStatus.PENDING

    engine.begin(task.id, f"{task.id}:b", project_id=project.id)
    final = engine.complete(task.id, f"{task.id}:b", {}, project_id=project.id)

    assert final.status is TaskStatus.DONE
    assert all(step.status is StepStatus.DONE for step in repo.get_steps(task.id))
    assert repo.latest_checkpoint(task.id) is not None
    event_types = [event.type for event in repo.list_events(task.id)]
    assert event_types.count("task_started") == 1
    assert {"step_started", "step_done", "task_done"} <= set(event_types)


def test_double_start_does_not_repeat_attempt(repo, project, db):
    task = repo.create_task(project.id, "один шаг", Plan((StepSpec("a", "A"),)))
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    with pytest.raises(RuntimeError, match="не готов"):
        engine.begin(task.id, f"{task.id}:a", project_id=project.id)

    step = repo.get_step(f"{task.id}:a")
    assert step.attempts == 1
    started = [event for event in repo.list_events(task.id) if event.type == "step_started"]
    assert len(started) == 1


def test_failure_retries_then_blocks_dependents(repo, project, db):
    task = repo.create_task(
        project.id,
        "провал",
        Plan(
            (
                StepSpec("a", "A", max_attempts=2),
                StepSpec("b", "B", depends_on=("a",)),
            )
        ),
    )
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    after_first = engine.fail(task.id, f"{task.id}:a", "boom", project_id=project.id)
    step = repo.get_step(f"{task.id}:a")
    assert after_first.status is TaskStatus.RUNNING
    assert step.status is StepStatus.PENDING
    assert step.attempts == 1
    assert "boom" in (step.error or "")

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    final = engine.fail(task.id, f"{task.id}:a", "boom снова", project_id=project.id)

    steps = {item.id: item for item in repo.get_steps(task.id)}
    assert final.status is TaskStatus.FAILED
    assert steps[f"{task.id}:a"].status is StepStatus.FAILED
    assert steps[f"{task.id}:a"].attempts == 2
    assert steps[f"{task.id}:b"].status is StepStatus.BLOCKED
    assert "провален" in (final.error or "")
    failed_events = [event for event in repo.list_events(task.id) if event.type == "step_failed"]
    assert [event.payload["will_retry"] for event in failed_events] == [True, False]


def test_recover_retries_interrupted_step(repo, project, db):
    task = repo.create_task(
        project.id,
        "падение",
        Plan((StepSpec("a", "A", max_attempts=2),)),
    )
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    recovered = engine.recover(task.id, project_id=project.id)

    step = repo.get_step(f"{task.id}:a")
    assert recovered.status is TaskStatus.RUNNING
    assert step.status is StepStatus.PENDING
    assert step.attempts == 1
    assert any(event.type == "task_recovered" for event in repo.list_events(task.id))

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    assert repo.get_step(f"{task.id}:a").attempts == 2
    assert engine.complete(task.id, f"{task.id}:a", {}, project_id=project.id).status is TaskStatus.DONE


def test_recover_exhausted_attempt_fails_task(repo, project, db):
    task = repo.create_task(
        project.id,
        "падение без попыток",
        Plan((StepSpec("a", "A", max_attempts=1),)),
    )
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    final = engine.recover(task.id, project_id=project.id)

    step = repo.get_step(f"{task.id}:a")
    assert final.status is TaskStatus.FAILED
    assert step.status is StepStatus.FAILED
    assert step.attempts == 1
    assert "прервано" in (step.error or "")


def test_skip_unblocks_dependents_and_finishes_task(repo, project, db):
    task = repo.create_task(
        project.id,
        "пропуск",
        Plan(
            (
                StepSpec("optional", "Необязательный"),
                StepSpec("after", "После", depends_on=("optional",)),
            )
        ),
    )
    engine = _engine(db)

    engine.skip(task.id, f"{task.id}:optional", "не требуется", project_id=project.id)
    steps = {item.id: item for item in repo.get_steps(task.id)}
    assert steps[f"{task.id}:optional"].status is StepStatus.SKIPPED
    assert f"{task.id}:after" in {item.id for item in repo.ready_steps(task.id)}

    engine.begin(task.id, f"{task.id}:after", project_id=project.id)
    final = engine.complete(task.id, f"{task.id}:after", {}, project_id=project.id)
    assert final.status is TaskStatus.DONE


def test_step_access_is_scoped_to_project(repo, project, db, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    foreign = repo.create_project("other", str(other))
    task = repo.create_task(project.id, "свой", Plan((StepSpec("a", "A"),)))
    engine = _engine(db)

    with pytest.raises(PermissionError):
        engine.begin(task.id, f"{task.id}:a", project_id=foreign.id)

    foreign_task = repo.create_task(foreign.id, "чужой", Plan((StepSpec("x", "X"),)))
    with pytest.raises(PermissionError):
        engine.begin(foreign_task.id, f"{foreign_task.id}:x", project_id=project.id)
    with pytest.raises(PermissionError):
        engine.complete(task.id, f"{foreign_task.id}:x", {}, project_id=project.id)


def test_cancel_blocks_unfinished_steps(repo, project, db):
    task = repo.create_task(
        project.id,
        "отмена",
        Plan((StepSpec("a", "A"), StepSpec("b", "B"))),
    )
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    final = engine.cancel(task.id, "остановлено", project_id=project.id)

    assert final.status is TaskStatus.CANCELLED
    assert {step.status for step in repo.get_steps(task.id)} == {StepStatus.BLOCKED}
    assert any(event.type == "task_cancelled" for event in repo.list_events(task.id))


def test_cancel_does_not_rewrite_terminal_status(repo, project, db):
    task = repo.create_task(project.id, "готово", Plan((StepSpec("a", "A"),)))
    engine = _engine(db)

    engine.begin(task.id, f"{task.id}:a", project_id=project.id)
    engine.complete(task.id, f"{task.id}:a", {}, project_id=project.id)
    assert repo.get_task(task.id).status is TaskStatus.DONE

    result = engine.cancel(task.id, "поздно", project_id=project.id)
    assert result.status is TaskStatus.DONE
    assert not any(event.type == "task_cancelled" for event in repo.list_events(task.id))


def test_skip_all_steps_starts_and_completes_task(repo, project, db):
    task = repo.create_task(
        project.id,
        "только необязательный шаг",
        Plan((StepSpec("optional", "Необязательный"),)),
    )
    engine = _engine(db)

    final = engine.skip(task.id, f"{task.id}:optional", "не нужно", project_id=project.id)

    assert final.status is TaskStatus.DONE
    event_types = [event.type for event in repo.list_events(task.id)]
    assert event_types.index("task_started") < event_types.index("step_skipped")
    assert event_types[-1] == "task_done"
