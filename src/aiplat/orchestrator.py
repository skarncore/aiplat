"""Движок выполнения задач.

Минимальный, но честный оркестратор: зависимости, повторы с ограничением,
контрольные точки, восстановление после падения, защита от зацикливания.

Осознанно не строим второй полноценный оркестратор: шаги описываются
декларативным планом, а исполнение остаётся в одном цикле. TAKT при
необходимости займёт место этого цикла, не меняя модели состояния.

Независимые шаги одной пачки выполняются в пуле потоков. Обработчик шага может
писать в БД через `ctx.artifact()` и читать через `ctx.repo`; все операции с
SQLite (транзакции и прямые запросы к соединению) сериализуются блокировкой
`Database`, поэтому рабочий поток не увидит незавершённую транзакцию другого.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .models import (
    Artifact,
    Plan,
    Project,
    Step,
    StepStatus,
    Task,
    TaskResult,
    TaskStatus,
)
from .storage import Database
from .tasks import TaskRepository, now


class UnknownStepKind(RuntimeError):
    pass


@dataclass
class StepContext:
    """Всё, что нужно обработчику шага. Больше он ничего не получает."""

    task: Task
    step: Step
    project: Project
    root: Path
    repo: TaskRepository

    def artifact(self, path: str | Path, *, kind: str = "file") -> Artifact:
        return self.repo.add_artifact(self.task.id, self.step.id, str(path), kind=kind)


Handler = Callable[[StepContext], Mapping[str, Any] | None]


class Engine:
    def __init__(
        self,
        db: Database,
        handlers: Mapping[str, Handler] | None = None,
        *,
        max_parallel: int = 1,
    ) -> None:
        if max_parallel < 1:
            raise ValueError("max_parallel должен быть >= 1")
        self.db = db
        self.repo = TaskRepository(db)
        self.handlers: dict[str, Handler] = dict(handlers or {})
        self.max_parallel = max_parallel

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    # ── публичный API ───────────────────────────────────────────────────
    def run(self, task_id: str, *, project_id: str | None = None) -> Task:
        task = self.repo.get_task(task_id, project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED):
            # Проваленная задача не перезапускается молча: причины уже зафиксированы.
            return task

        self.repo.set_task_status(task_id, TaskStatus.RUNNING)
        self._event(task_id, None, "task_started", {"goal": task.goal})

        recovered = self.repo.recover_running(task_id)
        if recovered:
            self._event(
                task_id,
                None,
                "task_recovered",
                {"steps": [step.id for step in recovered]},
            )

        iterations = 0
        while True:
            task = self.repo.get_task(task_id)
            if task.status is TaskStatus.CANCELLED:
                return task

            remaining = task.max_total_steps - iterations
            if remaining <= 0:
                return self._abort(task, "превышен лимит выполненных шагов")

            ready = self.repo.ready_steps(task_id)
            if not ready:
                return self._finalize(task)

            batch = ready[: min(self.max_parallel, remaining)]
            self._execute_batch(task, batch)
            iterations += len(batch)

            task = self.repo.get_task(task_id)
            if task.status is TaskStatus.CANCELLED:
                return task

            failure = self._first_failure(task_id)
            if failure is not None:
                return self._fail(task, failure)

    def cancel(
        self,
        task_id: str,
        reason: str = "отменено пользователем",
        *,
        project_id: str | None = None,
    ) -> Task:
        task = self.repo.get_task(task_id, project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED):
            return task
        reason = reason or "отменено пользователем"
        self.repo.block_unfinished(task_id, reason)
        result = self._terminal_result(
            task, reason, "cancelled", "задача отменена"
        )
        self._event(
            task_id,
            None,
            "task_cancelled",
            {"reason": reason, "result_id": result.id},
        )
        return self.repo.set_task_status(task_id, TaskStatus.CANCELLED, reason)

    def status(self, task_id: str, *, project_id: str | None = None) -> dict[str, Any]:
        task = self.repo.get_task(task_id, project_id)
        steps = self.repo.get_steps(task_id)
        return {
            "task": {
                "id": task.id,
                "goal": task.goal,
                "status": task.status.value,
                "error": task.error,
                "updated_at": task.updated_at,
            },
            "steps": [
                {
                    "id": step.id,
                    "title": step.title,
                    "status": step.status.value,
                    "attempts": step.attempts,
                    "error": step.error,
                    "output": step.output,
                }
                for step in steps
            ],
            "checkpoint": self.repo.latest_checkpoint(task_id),
        }

    def record_result(
        self,
        task_id: str,
        summary: str,
        result: dict[str, Any] | None = None,
        *,
        acceptance_met: bool | None = None,
        acceptance_note: str | None = None,
        author: str = "agent",
        source: str = "engine",
        project_id: str | None = None,
    ) -> TaskResult:
        """Фиксирует результат, не меняя статус задачи."""
        task = self.repo.get_task(task_id, project_id)
        outcome = {
            TaskStatus.DONE: "done",
            TaskStatus.FAILED: "failed",
            TaskStatus.CANCELLED: "cancelled",
        }.get(task.status, "done")
        return self.repo.add_result(
            task.id,
            summary,
            result=result,
            acceptance_met=acceptance_met,
            acceptance_note=acceptance_note,
            outcome=outcome,
            author=author,
            source=source,
            project_id=project_id,
        )

    def _terminal_result(
        self,
        task: Task,
        summary: str,
        outcome: str,
        note: str,
    ) -> TaskResult:
        """Пишет терминальный результат один раз, даже если переход повторён."""
        latest = self.repo.latest_result(task.id)
        if latest is not None and latest.outcome == outcome:
            return latest
        return self.repo.add_result(
            task.id,
            summary,
            outcome=outcome,
            acceptance_met=False,
            acceptance_note=note,
            author="engine",
            source="engine",
        )

    def complete_task(
        self,
        task_id: str,
        summary: str,
        result: dict[str, Any] | None = None,
        *,
        acceptance_met: bool | None = None,
        acceptance_note: str | None = None,
        author: str = "agent",
        source: str = "engine",
        project_id: str | None = None,
    ) -> Task:
        """Записывает результат и закрывает задачу, если все шаги терминальны.

        Для уже завершённой задачи добавляет ревизию результата и не меняет
        статус: это позволяет уточнить итог, не переоткрывая работу.
        """
        task = self.repo.get_task(task_id, project_id)
        terminal = task.status in (
            TaskStatus.DONE,
            TaskStatus.CANCELLED,
            TaskStatus.FAILED,
        )
        if not terminal:
            steps = self.repo.get_steps(task.id)
            if not steps:
                raise RuntimeError("нельзя завершить задачу без плана")
            open_steps = [step.id for step in steps if not step.status.terminal]
            if open_steps:
                raise RuntimeError(
                    "не все шаги завершены: " + ", ".join(open_steps)
                )

        recorded = self.record_result(
            task.id,
            summary,
            result,
            acceptance_met=acceptance_met,
            acceptance_note=acceptance_note,
            author=author,
            source=source,
            project_id=project_id,
        )
        if terminal:
            return self.repo.get_task(task.id)
        return self._finalize(task, result_id=recorded.id)

    # ── пошаговое исполнение агентом ────────────────────────────────────
    # Агенту не нужен серверный обработчик: он сам выполняет шаг и сообщает
    # результат. Сервер хранит план, зависимости, попытки и чекпоинты.

    def begin(self, task_id: str, step_id: str, *, project_id: str | None = None) -> Step:
        """Захватывает готовый шаг. Попытка учитывается до начала работы."""
        task = self.repo.get_task(task_id, project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED):
            raise RuntimeError(f"задача уже завершена: {task.status.value}")

        step = self._require_step(task, step_id)
        ready = {item.id for item in self.repo.ready_steps(task_id)}
        if step.id not in ready:
            raise RuntimeError(
                f"шаг {step.id} не готов к запуску "
                f"(статус {step.status.value}: зависимости не выполнены "
                "или шаг уже запущен)"
            )

        if self.repo.start_task(task_id):
            self._event(
                task_id,
                None,
                "task_started",
                {"goal": task.goal, "source": "agent"},
            )

        started = self.repo.start_step(step.id)
        self._event(
            task_id,
            started.id,
            "step_started",
            {
                "kind": started.kind,
                "attempt": started.attempts,
                "max_attempts": started.max_attempts,
                "source": "agent",
            },
        )
        return started

    def complete(
        self,
        task_id: str,
        step_id: str,
        output: Mapping[str, Any] | None = None,
        *,
        project_id: str | None = None,
    ) -> Task:
        """Фиксирует результат шага, чекпоинт и, если план закрыт, задачу."""
        task = self.repo.get_task(task_id, project_id)
        step = self._require_step(task, step_id)
        if step.status is not StepStatus.RUNNING:
            raise RuntimeError(f"шаг {step.id} не выполняется: {step.status.value}")

        updated = self.repo.complete_step(step.id, dict(output or {}))
        self._event(
            task.id,
            step.id,
            "step_done",
            {
                "attempt": updated.attempts,
                "output_keys": sorted(updated.output or {}),
                "source": "agent",
            },
        )
        self.repo.add_checkpoint(task.id, step.id, self.repo.snapshot(task.id))
        return self.refresh(task.id, project_id=project_id)

    def fail(
        self,
        task_id: str,
        step_id: str,
        error: str,
        *,
        project_id: str | None = None,
    ) -> Task:
        """Фиксирует провал: повтор, если попытки остались, иначе провал задачи."""
        task = self.repo.get_task(task_id, project_id)
        step = self._require_step(task, step_id)
        if step.status is not StepStatus.RUNNING:
            raise RuntimeError(f"шаг {step.id} не выполняется: {step.status.value}")

        message = str(error).strip() or "шаг провален без сообщения"
        updated = self.repo.fail_step(step.id, message)
        self._event(
            task.id,
            step.id,
            "step_failed",
            {
                "error": message,
                "attempt": updated.attempts,
                "will_retry": updated.status is StepStatus.PENDING,
                "next_status": updated.status.value,
                "source": "agent",
            },
        )

        if updated.status is StepStatus.FAILED:
            return self._fail(task, updated)
        return self.refresh(task.id, project_id=project_id)

    def skip(
        self,
        task_id: str,
        step_id: str,
        reason: str | None = None,
        *,
        project_id: str | None = None,
    ) -> Task:
        """Пропускает необязательный шаг; зависимые шаги становятся готовы."""
        task = self.repo.get_task(task_id, project_id)
        step = self._require_step(task, step_id)
        if step.status not in (StepStatus.PENDING, StepStatus.RUNNING):
            raise RuntimeError(f"шаг {step.id} нельзя пропустить: {step.status.value}")

        # Пропуск — тоже ход исполнения: задача не должна переходить
        # из pending сразу в done в обход running.
        if self.repo.start_task(task.id):
            self._event(
                task.id,
                None,
                "task_started",
                {"goal": task.goal, "source": "agent"},
            )

        updated = self.repo.skip_step(step.id, reason)
        self._event(
            task.id,
            step.id,
            "step_skipped",
            {"reason": reason, "source": "agent"},
        )
        self.repo.add_checkpoint(task.id, updated.id, self.repo.snapshot(task.id))
        return self.refresh(task.id, project_id=project_id)

    def recover(self, task_id: str, *, project_id: str | None = None) -> Task:
        """Возвращает прерванные шаги в работу; исчерпанные — проваливает."""
        task = self.repo.get_task(task_id, project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED):
            return task

        recovered = self.repo.recover_running(task_id)
        if recovered:
            self._event(
                task_id,
                None,
                "task_recovered",
                {
                    "steps": [
                        {
                            "id": step.id,
                            "status": step.status.value,
                            "attempts": step.attempts,
                        }
                        for step in recovered
                    ],
                    "source": "agent",
                },
            )

        failed = self._first_failure(task_id)
        if failed is not None:
            return self._fail(task, failed)
        return self.refresh(task_id, project_id=project_id)

    def refresh(self, task_id: str, *, project_id: str | None = None) -> Task:
        """Завершает задачу, если все шаги закрыты или работа зашла в тупик."""
        task = self.repo.get_task(task_id, project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED):
            return task

        steps = self.repo.get_steps(task_id)
        if not steps:
            return self._abort(task, "план пуст")
        if all(step.status.terminal for step in steps):
            return self._finalize(task)
        if any(step.status is StepStatus.RUNNING for step in steps):
            return task
        if self.repo.ready_steps(task_id):
            return task
        return self._finalize(task)

    def _require_step(self, task: Task, step_id: str) -> Step:
        step = self.repo.get_step(step_id)
        if step.task_id != task.id:
            raise PermissionError(
                f"шаг {step.id} принадлежит задаче {step.task_id}, а не {task.id}"
            )
        return step

    # ── исполнение ──────────────────────────────────────────────────────
    def _execute_batch(self, task: Task, steps: list[Step]) -> None:
        """Готовит пачку и исполняет её: до `max_parallel` независимых шагов."""
        project = self.repo.get_project(task.project_id)
        root = Path(project.root_path)

        prepared: list[tuple[Step, Handler, StepContext]] = []
        for step in steps:
            started, handler = self._begin_step(task, step)
            if handler is None:
                continue
            prepared.append(
                (
                    started,
                    handler,
                    StepContext(
                        task=task,
                        step=started,
                        project=project,
                        root=root,
                        repo=self.repo,
                    ),
                )
            )

        if not prepared:
            return
        if len(prepared) == 1:
            step, handler, context = prepared[0]
            self._invoke(task, step, handler, context)
            return

        # Обработчики — в пуле, записи в БД — только в этом потоке.
        with ThreadPoolExecutor(max_workers=len(prepared)) as pool:
            futures = {
                pool.submit(handler, context): (step, context)
                for step, handler, context in prepared
            }
            for future in as_completed(futures):
                step, context = futures[future]
                try:
                    output = future.result()
                except Exception as error:  # noqa: BLE001 — ошибка шага не роняет движок
                    self._record_failure(task, step, error)
                else:
                    self._record_success(task, step, output)

    def _begin_step(self, task: Task, step: Step) -> tuple[Step, Handler | None]:
        started = self.repo.start_step(step.id)
        self._event(
            task.id,
            started.id,
            "step_started",
            {
                "kind": started.kind,
                "attempt": started.attempts,
                "max_attempts": started.max_attempts,
            },
        )

        handler = self.handlers.get(started.kind)
        if handler is None:
            updated = self.repo.fail_step(
                started.id, f"нет обработчика для вида шага: {started.kind}"
            )
            self._event(
                task.id,
                started.id,
                "step_failed",
                {"error": updated.error, "attempt": updated.attempts},
            )
            return started, None
        return started, handler

    def _invoke(
        self,
        task: Task,
        step: Step,
        handler: Handler,
        context: StepContext,
    ) -> None:
        try:
            output = handler(context)
        except Exception as error:  # noqa: BLE001 — ошибка шага не должна ронять движок
            self._record_failure(task, step, error)
        else:
            self._record_success(task, step, output)

    def _record_failure(self, task: Task, step: Step, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"
        updated = self.repo.fail_step(step.id, message)
        self._event(
            task.id,
            step.id,
            "step_failed",
            {
                "error": message,
                "attempt": updated.attempts,
                "will_retry": updated.status is StepStatus.PENDING,
                "next_status": updated.status.value,
            },
        )

    def _record_success(
        self,
        task: Task,
        step: Step,
        output: Mapping[str, Any] | None,
    ) -> None:
        updated = self.repo.complete_step(step.id, dict(output or {}))
        self._event(
            task.id,
            step.id,
            "step_done",
            {"attempt": updated.attempts, "output_keys": sorted(updated.output or {})},
        )
        self.repo.add_checkpoint(task.id, step.id, self.repo.snapshot(task.id))

    # ── завершение ──────────────────────────────────────────────────────
    def _first_failure(self, task_id: str) -> Step | None:
        for step in self.repo.get_steps(task_id):
            if step.status is StepStatus.FAILED:
                return step
        return None

    def _fail(self, task: Task, step: Step) -> Task:
        reason = f"шаг «{step.title}» провален: {step.error}"
        self.repo.block_unfinished(task.id, f"заблокировано после падения шага {step.id}")
        result = self._terminal_result(
            task, reason, "failed", f"провален шаг {step.id}"
        )
        self._event(
            task.id,
            step.id,
            "task_failed",
            {"reason": reason, "result_id": result.id},
        )
        return self.repo.set_task_status(task.id, TaskStatus.FAILED, reason)

    def _abort(self, task: Task, reason: str) -> Task:
        self.repo.block_unfinished(task.id, reason)
        result = self._terminal_result(
            task, reason, "failed", "задача прервана"
        )
        self._event(
            task.id,
            None,
            "task_aborted",
            {"reason": reason, "result_id": result.id},
        )
        return self.repo.set_task_status(task.id, TaskStatus.FAILED, reason)

    def _finalize(self, task: Task, *, result_id: str | None = None) -> Task:
        steps = self.repo.get_steps(task.id)
        if not steps:
            return self._abort(task, "план пуст")

        unfinished = [step for step in steps if not step.status.terminal]
        if unfinished:
            reason = "нет готовых шагов: зависимости невыполнимы"
            self.repo.block_unfinished(task.id, reason)
            result = self._terminal_result(
                task, reason, "failed", "тупик в плане"
            )
            self._event(
                task.id,
                None,
                "task_deadlock",
                {"steps": [s.id for s in unfinished], "result_id": result.id},
            )
            return self.repo.set_task_status(task.id, TaskStatus.FAILED, reason)

        if task.status is not TaskStatus.DONE:
            latest = result_id
            if latest is None:
                current = self.repo.latest_result(task.id)
                latest = current.id if current is not None else None
            self._event(
                task.id,
                None,
                "task_done",
                {
                    "finished_at": now(),
                    "result_id": latest,
                    "result_missing": latest is None,
                },
            )
        return self.repo.set_task_status(task.id, TaskStatus.DONE)

    # ── служебное ───────────────────────────────────────────────────────
    def _event(
        self,
        task_id: str,
        step_id: str | None,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.repo.add_event(task_id, step_id, event_type, payload)


def plan_from_dicts(steps: list[dict[str, Any]]) -> Plan:
    """Удобно строить план из JSON/MCP/CLI."""
    from .models import StepSpec

    specs = []
    for raw in steps:
        specs.append(
            StepSpec(
                id=str(raw["id"]),
                title=str(raw.get("title") or raw["id"]),
                kind=str(raw.get("kind") or "default"),
                depends_on=tuple(raw.get("depends_on") or ()),
                input=raw.get("input") or {},
                max_attempts=raw.get("max_attempts"),
            )
        )
    return Plan(tuple(specs))
