"""Доменные модели платформы.

Модели намеренно не зависят от хранилища: их используют и движок задач,
и тесты, и будущие адаптеры (CLI, MCP, HTTP).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"

    @property
    def terminal(self) -> bool:
        return self in (StepStatus.DONE, StepStatus.SKIPPED)


@dataclass(frozen=True)
class StepSpec:
    """Шаг плана. План декларативен: движок сам решает, когда шаг готов."""

    id: str
    title: str
    kind: str = "default"
    depends_on: tuple[str, ...] = ()
    input: Mapping[str, Any] = field(default_factory=dict)
    max_attempts: int | None = None


@dataclass(frozen=True)
class Plan:
    steps: tuple[StepSpec, ...]

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not self.steps:
            raise ValueError("план не может быть пустым")

        ids = [step.id for step in self.steps]
        duplicates = {step_id for step_id in ids if ids.count(step_id) > 1}
        if duplicates:
            raise ValueError(f"повторяющиеся шаги: {sorted(duplicates)}")

        known = set(ids)
        for step in self.steps:
            for dependency in step.depends_on:
                if dependency not in known:
                    raise ValueError(f"шаг {step.id} зависит от неизвестного шага {dependency}")
                if dependency == step.id:
                    raise ValueError(f"шаг {step.id} зависит сам от себя")

        self._check_cycles()

    def _check_cycles(self) -> None:
        graph = {step.id: step.depends_on for step in self.steps}
        state: dict[str, int] = {}

        def visit(node: str, path: list[str]) -> None:
            mark = state.get(node, 0)
            if mark == 1:
                cycle = " -> ".join([*path[path.index(node) :], node])
                raise ValueError(f"цикл в зависимостях: {cycle}")
            if mark == 2:
                return
            state[node] = 1
            for dependency in graph[node]:
                visit(dependency, [*path, node])
            state[node] = 2

        for node in graph:
            visit(node, [])

    def topological_order(self) -> list[StepSpec]:
        by_id = {step.id: step for step in self.steps}
        ordered: list[StepSpec] = []
        visited: set[str] = set()

        def visit(step: StepSpec) -> None:
            if step.id in visited:
                return
            for dependency in step.depends_on:
                visit(by_id[dependency])
            visited.add(step.id)
            ordered.append(step)

        for step in self.steps:
            visit(step)
        return ordered


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    root_path: str
    created_at: str
    config: dict[str, Any]


@dataclass(frozen=True)
class Task:
    id: str
    project_id: str
    goal: str
    status: TaskStatus
    acceptance: str | None
    max_attempts: int
    max_total_steps: int
    created_at: str
    updated_at: str
    error: str | None


@dataclass(frozen=True)
class Step:
    id: str
    task_id: str
    ordinal: int
    title: str
    kind: str
    status: StepStatus
    input: dict[str, Any]
    output: dict[str, Any] | None
    attempts: int
    max_attempts: int
    idempotency_key: str
    error: str | None
    started_at: str | None
    finished_at: str | None


@dataclass(frozen=True)
class Artifact:
    id: str
    task_id: str
    step_id: str | None
    kind: str
    path: str
    checksum: str | None
    created_at: str


@dataclass(frozen=True)
class Event:
    id: int
    task_id: str
    step_id: str | None
    type: str
    payload: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class TaskResult:
    id: str
    task_id: str
    summary: str
    result: dict[str, Any]
    acceptance_met: bool | None
    acceptance_note: str | None
    outcome: str
    author: str
    source: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "summary": self.summary,
            "result": self.result,
            "acceptance_met": self.acceptance_met,
            "acceptance_note": self.acceptance_note,
            "outcome": self.outcome,
            "author": self.author,
            "source": self.source,
            "created_at": self.created_at,
        }
