"""Репозиторий задач: состояние, шаги, зависимости, события, чекпоинты.

Здесь нет бизнес-логики выполнения — только атомарные переходы состояний.
Это позволяет движку возобновлять работу после падения: любое состояние,
которое видно в базе, было зафиксировано транзакцией.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from .models import (
    Artifact,
    Event,
    Plan,
    Project,
    Step,
    StepStatus,
    Task,
    TaskResult,
    TaskStatus,
)
from .storage import Database


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _unjson(value: str | None, default: Any = None) -> Any:
    if not value:
        return {} if default is None else default
    return json.loads(value)


def _project(row: Any) -> Project:
    return Project(
        id=row["id"],
        name=row["name"],
        root_path=row["root_path"],
        created_at=row["created_at"],
        config=_unjson(row["config_json"]),
    )


def _task(row: Any) -> Task:
    return Task(
        id=row["id"],
        project_id=row["project_id"],
        goal=row["goal"],
        status=TaskStatus(row["status"]),
        acceptance=row["acceptance"],
        max_attempts=row["max_attempts"],
        max_total_steps=row["max_total_steps"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        error=row["error"],
    )


def _step(row: Any) -> Step:
    return Step(
        id=row["id"],
        task_id=row["task_id"],
        ordinal=row["ordinal"],
        title=row["title"],
        kind=row["kind"],
        status=StepStatus(row["status"]),
        input=_unjson(row["input_json"]),
        output=None if row["output_json"] is None else _unjson(row["output_json"]),
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        idempotency_key=row["idempotency_key"],
        error=row["error"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


def _artifact(row: Any) -> Artifact:
    return Artifact(
        id=row["id"],
        task_id=row["task_id"],
        step_id=row["step_id"],
        kind=row["kind"],
        path=row["path"],
        checksum=row["checksum"],
        created_at=row["created_at"],
    )


def _event(row: Any) -> Event:
    return Event(
        id=row["id"],
        task_id=row["task_id"],
        step_id=row["step_id"],
        type=row["type"],
        payload=_unjson(row["payload_json"]),
        created_at=row["created_at"],
    )


def _result(row: Any) -> TaskResult:
    return TaskResult(
        id=row["id"],
        task_id=row["task_id"],
        summary=row["summary"],
        result=_unjson(row["result_json"]),
        acceptance_met=(
            None if row["acceptance_met"] is None else bool(row["acceptance_met"])
        ),
        acceptance_note=row["acceptance_note"],
        outcome=row["outcome"],
        author=row["author"],
        source=row["source"],
        created_at=row["created_at"],
    )


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ── проекты ─────────────────────────────────────────────────────────
    def create_project(
        self,
        name: str,
        root_path: str,
        *,
        project_id: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> Project:
        project_id = project_id or new_id("prj")
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO projects(id, name, root_path, created_at, config_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (project_id, name, str(root_path), now(), _json(config or {})),
            )
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> Project:
        row = self.db.conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"проект не найден: {project_id}")
        return _project(row)

    def get_project_by_root(self, root_path: str) -> Project | None:
        row = self.db.conn.execute(
            "SELECT * FROM projects WHERE root_path = ?", (str(root_path),)
        ).fetchone()
        return None if row is None else _project(row)

    def list_projects(self) -> list[Project]:
        rows = self.db.conn.execute("SELECT * FROM projects ORDER BY created_at").fetchall()
        return [_project(row) for row in rows]

    # ── задачи ──────────────────────────────────────────────────────────
    def create_task(
        self,
        project_id: str,
        goal: str,
        plan: Plan,
        *,
        acceptance: str | None = None,
        max_attempts: int = 3,
        max_total_steps: int = 200,
        task_id: str | None = None,
    ) -> Task:
        task_id = task_id or new_id("task")
        timestamp = now()
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO tasks(id, project_id, goal, acceptance, status, max_attempts, "
                "max_total_steps, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    project_id,
                    goal,
                    acceptance,
                    TaskStatus.PENDING.value,
                    max_attempts,
                    max_total_steps,
                    timestamp,
                    timestamp,
                ),
            )

            step_ids: dict[str, str] = {}
            for ordinal, spec in enumerate(plan.steps):
                step_id = f"{task_id}:{spec.id}"
                step_ids[spec.id] = step_id
                cur.execute(
                    "INSERT INTO steps(id, task_id, ordinal, title, kind, status, input_json, "
                    "max_attempts, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        step_id,
                        task_id,
                        ordinal,
                        spec.title,
                        spec.kind,
                        StepStatus.PENDING.value,
                        _json(dict(spec.input)),
                        spec.max_attempts or max_attempts,
                        spec.id,
                    ),
                )

            for spec in plan.steps:
                for dependency in spec.depends_on:
                    cur.execute(
                        "INSERT INTO step_dependencies(step_id, depends_on) VALUES (?, ?)",
                        (step_ids[spec.id], step_ids[dependency]),
                    )

            cur.execute(
                "INSERT INTO events(task_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (task_id, "task_created", _json({"goal": goal, "steps": len(plan.steps)}), timestamp),
            )

        return self.get_task(task_id)

    def get_task(self, task_id: str, project_id: str | None = None) -> Task:
        row = self.db.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"задача не найдена: {task_id}")
        task = _task(row)
        if project_id is not None and task.project_id != project_id:
            raise PermissionError(
                f"задача {task_id} принадлежит проекту {task.project_id}, а не {project_id}"
            )
        return task

    def list_tasks(self, project_id: str) -> list[Task]:
        rows = self.db.conn.execute(
            "SELECT * FROM tasks WHERE project_id = ? ORDER BY created_at, rowid", (project_id,)
        ).fetchall()
        return [_task(row) for row in rows]

    def latest_task(self, project_id: str) -> Task | None:
        row = self.db.conn.execute(
            "SELECT * FROM tasks WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        return None if row is None else _task(row)

    def start_task(self, task_id: str) -> bool:
        """Атомарно переводит задачу из pending в running.

        Возвращает True только тому, кто действительно сменил статус: это
        защищает от двух событий task_started при одновременном старте.
        """
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
                (TaskStatus.RUNNING.value, now(), task_id, TaskStatus.PENDING.value),
            )
            return cur.rowcount == 1

    def set_task_status(self, task_id: str, status: TaskStatus, error: str | None = None) -> Task:
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE tasks SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status.value, error, now(), task_id),
            )
        return self.get_task(task_id)

    # ── результаты задач ────────────────────────────────────────────────
    def add_result(
        self,
        task_id: str,
        summary: str,
        *,
        result: dict[str, Any] | None = None,
        acceptance_met: bool | None = None,
        acceptance_note: str | None = None,
        outcome: str = "done",
        author: str = "agent",
        source: str = "mcp",
        project_id: str | None = None,
    ) -> TaskResult:
        """Добавляет ревизию результата. История не перезаписывается."""
        task = self.get_task(task_id, project_id)
        text = (summary or "").strip()
        if not text:
            raise ValueError("summary результата не может быть пустым")
        if len(text) > 2000:
            raise ValueError("summary результата длиннее 2000 символов")
        if result is not None and not isinstance(result, dict):
            raise ValueError("result должен быть JSON-объектом")
        if acceptance_met is not None and not isinstance(acceptance_met, bool):
            raise ValueError("acceptance_met должен быть true, false или null")
        if outcome not in {"done", "failed", "cancelled"}:
            raise ValueError("outcome должен быть done|failed|cancelled")

        payload = result or {}
        encoded = json.dumps(payload, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > 64 * 1024:
            raise ValueError("result больше 64 КиБ; используйте artifacts")

        result_id = new_id("res")
        timestamp = now()
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO task_results(id, task_id, summary, result_json, acceptance_met, "
                "acceptance_note, outcome, author, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    result_id,
                    task.id,
                    text,
                    _json(payload),
                    None if acceptance_met is None else int(acceptance_met),
                    acceptance_note,
                    outcome,
                    author,
                    source,
                    timestamp,
                ),
            )
            cur.execute(
                "INSERT INTO events(task_id, type, payload_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    task.id,
                    "task_result_recorded",
                    _json(
                        {
                            "result_id": result_id,
                            "outcome": outcome,
                            "acceptance_met": acceptance_met,
                            "source": source,
                        }
                    ),
                    timestamp,
                ),
            )
        return self.latest_result(task.id)  # type: ignore[return-value]

    def latest_result(self, task_id: str) -> TaskResult | None:
        row = self.db.conn.execute(
            "SELECT * FROM task_results WHERE task_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return None if row is None else _result(row)

    def list_results(self, task_id: str, limit: int = 10) -> list[TaskResult]:
        limit = max(1, min(int(limit), 50))
        rows = self.db.conn.execute(
            "SELECT * FROM task_results WHERE task_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (task_id, limit),
        ).fetchall()
        return [_result(row) for row in rows]

    def results_count(self, task_id: str) -> int:
        return int(
            self.db.conn.execute(
                "SELECT COUNT(*) FROM task_results WHERE task_id = ?", (task_id,)
            ).fetchone()[0]
        )

    # ── шаги ────────────────────────────────────────────────────────────
    def get_steps(self, task_id: str) -> list[Step]:
        rows = self.db.conn.execute(
            "SELECT * FROM steps WHERE task_id = ? ORDER BY ordinal", (task_id,)
        ).fetchall()
        return [_step(row) for row in rows]

    def get_step(self, step_id: str) -> Step:
        row = self.db.conn.execute("SELECT * FROM steps WHERE id = ?", (step_id,)).fetchone()
        if row is None:
            raise KeyError(f"шаг не найден: {step_id}")
        return _step(row)

    def ready_steps(self, task_id: str) -> list[Step]:
        rows = self.db.conn.execute(
            """
            SELECT s.* FROM steps s
            WHERE s.task_id = ?
              AND s.status = ?
              AND NOT EXISTS (
                  SELECT 1
                  FROM step_dependencies d
                  JOIN steps dep ON dep.id = d.depends_on
                  WHERE d.step_id = s.id AND dep.status NOT IN (?, ?)
              )
            ORDER BY s.ordinal
            """,
            (task_id, StepStatus.PENDING.value, StepStatus.DONE.value, StepStatus.SKIPPED.value),
        ).fetchall()
        return [_step(row) for row in rows]

    def start_step(self, step_id: str) -> Step:
        """Переводит шаг в running и увеличивает счётчик попыток.

        Счётчик увеличивается до выполнения: если процесс упадёт, попытка
        уже учтена, и восстановление не сможет повторять её бесконечно.
        """
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE steps SET status = ?, attempts = attempts + 1, started_at = ?, "
                "error = NULL WHERE id = ? AND status = ?",
                (StepStatus.RUNNING.value, now(), step_id, StepStatus.PENDING.value),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"шаг {step_id} не был готов к запуску")
        return self.get_step(step_id)

    def complete_step(self, step_id: str, output: dict[str, Any] | None = None) -> Step:
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE steps SET status = ?, output_json = ?, finished_at = ?, error = NULL "
                "WHERE id = ?",
                (StepStatus.DONE.value, _json(output or {}), now(), step_id),
            )
        return self.get_step(step_id)

    def skip_step(self, step_id: str, reason: str | None = None) -> Step:
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE steps SET status = ?, error = ?, finished_at = ? "
                "WHERE id = ? AND status IN (?, ?)",
                (
                    StepStatus.SKIPPED.value,
                    reason,
                    now(),
                    step_id,
                    StepStatus.PENDING.value,
                    StepStatus.RUNNING.value,
                ),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"шаг {step_id} нельзя пропустить из текущего статуса")
        return self.get_step(step_id)

    def step_dependencies(self, task_id: str) -> dict[str, list[str]]:
        rows = self.db.conn.execute(
            "SELECT d.step_id, d.depends_on FROM step_dependencies d "
            "JOIN steps s ON s.id = d.step_id WHERE s.task_id = ? ORDER BY s.ordinal",
            (task_id,),
        ).fetchall()
        result: dict[str, list[str]] = {}
        for row in rows:
            result.setdefault(row["step_id"], []).append(row["depends_on"])
        return result

    def fail_step(self, step_id: str, error: str) -> Step:
        step = self.get_step(step_id)
        retry = step.attempts < step.max_attempts
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE steps SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                (
                    StepStatus.PENDING.value if retry else StepStatus.FAILED.value,
                    error,
                    None if retry else now(),
                    step_id,
                ),
            )
        return self.get_step(step_id)

    def recover_running(self, task_id: str) -> list[Step]:
        """Возвращает прерванные шаги в работу или помечает их проваленными.

        Вызывается при старте выполнения: шаг в статусе running не может быть
        выполняющимся, если движок только что начал работу.
        """
        rows = self.db.conn.execute(
            "SELECT * FROM steps WHERE task_id = ? AND status = ?",
            (task_id, StepStatus.RUNNING.value),
        ).fetchall()
        recovered: list[Step] = []
        for row in rows:
            step = _step(row)
            exhausted = step.attempts >= step.max_attempts
            with self.db.transaction() as cur:
                cur.execute(
                    "UPDATE steps SET status = ?, error = ?, finished_at = ? "
                    "WHERE id = ? AND status = ?",
                    (
                        StepStatus.FAILED.value if exhausted else StepStatus.PENDING.value,
                        "прервано: выполнение остановлено до завершения шага",
                        now() if exhausted else None,
                        step.id,
                        StepStatus.RUNNING.value,
                    ),
                )
                changed = cur.rowcount == 1
            if not changed:
                # шаг уже восстановил другой вызов — не дублируем событие
                continue
            self.add_event(
                task_id,
                step.id,
                "step_recovered",
                {"exhausted": exhausted, "attempts": step.attempts},
            )
            recovered.append(self.get_step(step.id))
        return recovered

    def block_unfinished(self, task_id: str, reason: str) -> None:
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE steps SET status = ?, error = ?, finished_at = ? "
                "WHERE task_id = ? AND status IN (?, ?)",
                (
                    StepStatus.BLOCKED.value,
                    reason,
                    now(),
                    task_id,
                    StepStatus.PENDING.value,
                    StepStatus.RUNNING.value,
                ),
            )

    # ── артефакты, события, чекпоинты ───────────────────────────────────
    def add_artifact(
        self,
        task_id: str,
        step_id: str | None,
        path: str,
        *,
        kind: str = "file",
        checksum: str | None = None,
    ) -> Artifact:
        artifact_id = new_id("art")
        if checksum is None:
            try:
                with open(path, "rb") as handle:
                    checksum = hashlib.sha256(handle.read()).hexdigest()
            except OSError:
                checksum = None
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO artifacts(id, task_id, step_id, kind, path, checksum, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, task_id, step_id, kind, str(path), checksum, now()),
            )
        row = self.db.conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        assert row is not None
        return _artifact(row)

    def list_artifacts(self, task_id: str) -> list[Artifact]:
        rows = self.db.conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? ORDER BY created_at", (task_id,)
        ).fetchall()
        return [_artifact(row) for row in rows]

    def add_event(
        self,
        task_id: str,
        step_id: str | None,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO events(task_id, step_id, type, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, step_id, event_type, _json(payload or {}), now()),
            )

    def list_events(self, task_id: str) -> list[Event]:
        rows = self.db.conn.execute(
            "SELECT * FROM events WHERE task_id = ? ORDER BY id", (task_id,)
        ).fetchall()
        return [_event(row) for row in rows]

    def add_checkpoint(self, task_id: str, step_id: str | None, state: dict[str, Any]) -> str:
        checkpoint_id = new_id("ckpt")
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO checkpoints(id, task_id, step_id, state_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (checkpoint_id, task_id, step_id, _json(state), now()),
            )
        return checkpoint_id

    def latest_checkpoint(self, task_id: str) -> dict[str, Any] | None:
        row = self.db.conn.execute(
            "SELECT * FROM checkpoints WHERE task_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return None if row is None else _unjson(row["state_json"])

    def snapshot(self, task_id: str) -> dict[str, Any]:
        steps = self.get_steps(task_id)
        return {
            "steps": [
                {
                    "id": step.id,
                    "title": step.title,
                    "status": step.status.value,
                    "attempts": step.attempts,
                    "error": step.error,
                }
                for step in steps
            ]
        }

    # ── служебное ───────────────────────────────────────────────────────
    def steps_by_ids(self, step_ids: Iterable[str]) -> Sequence[Step]:
        ids = list(step_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self.db.conn.execute(
            f"SELECT * FROM steps WHERE id IN ({placeholders}) ORDER BY ordinal", ids
        ).fetchall()
        return [_step(row) for row in rows]
