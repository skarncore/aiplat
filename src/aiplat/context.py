"""Context pack: детерминированная сборка рабочего контекста.

Пакет не пересказывает чат. Он собирает:
* обязательное состояние задачи (цель, acceptance, открытые шаги);
* подтверждённые решения и ограничения;
* файлы и символы, которые трогали или искали;
* тесты и открытые вопросы;
* явные gaps, если данных не хватает.

Бюджет задаётся в токенах (оценка `chars / 4`). Must-have не выкидывается:
если он не влезает, пакет возвращает `must_exceeds_budget`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .codeintel import CodeIntel
from .memory import CONFIRMED, HYPOTHESIS, SqliteMemory
from .storage import Database
from .tasks import TaskRepository, new_id, now

PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|java|ts|tsx|js|jsx|md|json|ya?ml)")


def _task_step_files(
    db: Database,
    root: Path,
    task_id: str,
    step_limit: int | None,
) -> list[str]:
    rows = db.conn.execute(
        "SELECT ordinal, input_json, output_json FROM steps "
        "WHERE task_id = ? ORDER BY ordinal",
        (task_id,),
    ).fetchall()
    result: list[str] = []
    for row in rows:
        if step_limit is not None and row["ordinal"] >= step_limit:
            continue
        for raw in (row["input_json"], row["output_json"]):
            if not raw:
                continue
            try:
                text = json.dumps(json.loads(raw), ensure_ascii=False)
            except Exception:
                text = str(raw)
            for match in PATH_RE.findall(text):
                candidate = Path(match)
                absolute = candidate if candidate.is_absolute() else root / candidate
                if not absolute.is_file():
                    continue
                try:
                    relative = absolute.resolve().relative_to(root.resolve()).as_posix()
                except ValueError:
                    continue
                if relative not in result:
                    result.append(relative)
    return result


ALLOWED_KINDS = {
    "file",
    "symbol",
    "decision",
    "question",
    "command",
    "test",
    "note",
}


@dataclass(frozen=True)
class ContextItem:
    id: str
    project_id: str
    session_id: str | None
    checkpoint_id: str | None
    kind: str
    ref: str
    summary: str | None
    hash: str | None
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "session_id": self.session_id,
            "checkpoint_id": self.checkpoint_id,
            "kind": self.kind,
            "ref": self.ref,
            "summary": self.summary,
            "hash": self.hash,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class ContextCheckpoint:
    id: str
    project_id: str
    session_id: str | None
    task_id: str | None
    epoch: int
    summary: str
    state: dict[str, Any]
    token_estimate: int | None
    source: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "epoch": self.epoch,
            "summary": self.summary,
            "state": self.state,
            "token_estimate": self.token_estimate,
            "source": self.source,
            "created_at": self.created_at,
        }


def _row_item(row: Any) -> ContextItem:
    return ContextItem(
        id=row["id"],
        project_id=row["project_id"],
        session_id=row["session_id"],
        checkpoint_id=row["checkpoint_id"],
        kind=row["kind"],
        ref=row["ref"],
        summary=row["summary"],
        hash=row["hash"],
        created_at=row["created_at"],
    )


def _row_checkpoint(row: Any) -> ContextCheckpoint:
    try:
        state = json.loads(row["state_json"] or "{}")
    except Exception:
        state = {}
    return ContextCheckpoint(
        id=row["id"],
        project_id=row["project_id"],
        session_id=row["session_id"],
        task_id=row["task_id"],
        epoch=row["epoch"],
        summary=row["summary"],
        state=state,
        token_estimate=row["token_estimate"],
        source=row["source"],
        created_at=row["created_at"],
    )


class ContextRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _require_project(self, project_id: str) -> None:
        row = self.db.conn.execute(
            "SELECT 1 FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"проект не найден: {project_id}")

    def add_item(
        self,
        project_id: str,
        kind: str,
        ref: str,
        *,
        session_id: str | None = None,
        checkpoint_id: str | None = None,
        summary: str | None = None,
        hash: str | None = None,
        item_id: str | None = None,
    ) -> ContextItem:
        self._require_project(project_id)
        if kind not in ALLOWED_KINDS:
            raise ValueError(
                "kind должен быть: " + ", ".join(sorted(ALLOWED_KINDS))
            )
        value = (ref or "").strip()
        if not value:
            raise ValueError("ref не может быть пустым")
        item_id = item_id or new_id("ctx")
        timestamp = now()
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO context_items(id, project_id, session_id, checkpoint_id, "
                "kind, ref, summary, hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    project_id,
                    (session_id or "").strip() or None,
                    checkpoint_id,
                    kind,
                    value,
                    summary,
                    hash,
                    timestamp,
                ),
            )
        row = self.db.conn.execute(
            "SELECT * FROM context_items WHERE id = ?", (item_id,)
        ).fetchone()
        assert row is not None
        return _row_item(row)

    def list_items(
        self,
        project_id: str,
        *,
        session_id: str | None = None,
        limit: int = 200,
    ) -> list[ContextItem]:
        self._require_project(project_id)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        params.append(max(1, min(int(limit), 1000)))
        rows = self.db.conn.execute(
            "SELECT * FROM context_items WHERE " + " AND ".join(clauses)
            + " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            params,
        ).fetchall()
        return [_row_item(row) for row in rows]

    def add_checkpoint(
        self,
        project_id: str,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        epoch: int = 1,
        summary: str = "",
        state: dict[str, Any] | None = None,
        token_estimate: int | None = None,
        source: str = "agent",
    ) -> ContextCheckpoint:
        self._require_project(project_id)
        if task_id:
            TaskRepository(self.db).get_task(task_id, project_id)
        checkpoint_id = new_id("ckpt")
        timestamp = now()
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO context_checkpoints(id, project_id, session_id, task_id, "
                "epoch, summary, state_json, token_estimate, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    checkpoint_id,
                    project_id,
                    (session_id or "").strip() or None,
                    task_id,
                    int(epoch),
                    summary,
                    json.dumps(state or {}, ensure_ascii=False),
                    token_estimate,
                    source,
                    timestamp,
                ),
            )
        row = self.db.conn.execute(
            "SELECT * FROM context_checkpoints WHERE id = ?", (checkpoint_id,)
        ).fetchone()
        assert row is not None
        return _row_checkpoint(row)

    def latest_checkpoint(
        self,
        project_id: str,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> ContextCheckpoint | None:
        self._require_project(project_id)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        row = self.db.conn.execute(
            "SELECT * FROM context_checkpoints WHERE " + " AND ".join(clauses)
            + " ORDER BY created_at DESC, rowid DESC LIMIT 1",
            params,
        ).fetchone()
        return None if row is None else _row_checkpoint(row)

    def list_checkpoints(
        self,
        project_id: str,
        *,
        session_id: str | None = None,
        limit: int = 20,
    ) -> list[ContextCheckpoint]:
        self._require_project(project_id)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        params.append(max(1, min(int(limit), 100)))
        rows = self.db.conn.execute(
            "SELECT * FROM context_checkpoints WHERE " + " AND ".join(clauses)
            + " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            params,
        ).fetchall()
        return [_row_checkpoint(row) for row in rows]


def _estimate(value: Any) -> int:
    return max(1, round(len(json.dumps(value, ensure_ascii=False)) / 4))


def _dedupe(items: Iterable[ContextItem]) -> list[ContextItem]:
    seen: set[tuple[str, str]] = set()
    result: list[ContextItem] = []
    for item in items:
        key = (item.kind, item.ref)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _coverage(status: dict[str, Any], changes: dict[str, Any]) -> float | None:
    if status.get("mode") == "docs":
        return None
    files = int(status.get("files") or 0)
    if files == 0:
        return 0.0
    added = len(changes.get("added", []))
    return round(files / max(1, files + added), 3)


def _resolution_rate(status: dict[str, Any]) -> float | None:
    calls = int(status.get("calls") or 0)
    if calls == 0:
        return None
    unresolved = int(status.get("unresolved_calls") or 0)
    return round(1 - unresolved / calls, 3)


def _internal_resolution_rate(status: dict[str, Any]) -> float | None:
    """Точность по своему коду: external-вызовы не портят знаменатель."""
    calls = int(status.get("calls") or 0)
    external = int(status.get("external_calls") or 0)
    unresolved = int(status.get("unresolved_calls") or 0)
    internal_calls = calls - external
    if internal_calls <= 0:
        return None
    return round((calls - unresolved) / internal_calls, 3)


def _decision_view(item: Any) -> dict[str, Any]:
    return {
        "id": item.id,
        "statement": item.statement[:300],
        "source_ref": item.source_ref,
        "decision_id": (item.meta or {}).get("decision_id"),
        "created_at": item.created_at,
    }


def _question_view(item: Any) -> dict[str, Any]:
    return {
        "id": item.id,
        "kind": item.kind,
        "status": item.status,
        "statement": item.statement[:300],
        "source_ref": item.source_ref,
    }


def build_pack(
    db: Database,
    project_id: str,
    *,
    session_id: str | None = None,
    task_id: str | None = None,
    query: str = "",
    files: Iterable[str] | None = None,
    symbols: Iterable[str] | None = None,
    budget_tokens: int = 4000,
    latest_task: bool = False,
    step_limit: int | None = None,
    include_result: bool = True,
) -> dict[str, Any]:
    """Собирает контекстный пакет с бюджетом и явными gaps."""
    project = TaskRepository(db).get_project(project_id)
    intel = CodeIntel(db)
    memory = SqliteMemory(db)
    context = ContextRepository(db)

    status = intel.status(project_id)
    changes = intel.check_stale(project_id)
    gaps: list[str] = []

    task_requested = bool(task_id or latest_task)
    task = None
    if task_id:
        task = TaskRepository(db).get_task(task_id, project_id)
    elif latest_task:
        task = TaskRepository(db).latest_task(project_id)

    task_view: dict[str, Any] | None = None
    open_steps: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None
    if task is not None:
        steps = TaskRepository(db).get_steps(task.id)
        if step_limit is not None:
            steps = [step for step in steps if step.ordinal < step_limit]
        open_steps = [
            {"id": step.id, "title": step.title, "status": step.status.value}
            for step in steps
            if not step.status.terminal
        ]
        result = (
            TaskRepository(db).latest_result(task.id) if include_result else None
        )
        last_result = None if result is None else {
            "summary": result.summary[:400],
            "outcome": result.outcome,
            "acceptance_met": result.acceptance_met,
            "created_at": result.created_at,
        }
        task_view = {
            "id": task.id,
            "goal": task.goal,
            "acceptance": task.acceptance,
            "status": task.status.value,
            "open_steps": open_steps[:12],
            "last_result": last_result,
        }
    else:
        gaps.append("в проекте нет задачи: пакет собран без task/acceptance")

    constraints = memory.search(
        project_id, None, kinds=["constraint"], statuses=[CONFIRMED], limit=10
    )
    query_text = (query or "").strip()
    questions = memory.search(
        project_id,
        query_text or None,
        kinds=["question", "gap"],
        statuses=[CONFIRMED, HYPOTHESIS],
        limit=10,
    )
    decisions = memory.search(
        project_id,
        query_text or None,
        kinds=["decision"],
        statuses=[CONFIRMED],
        limit=8,
    )
    if query_text and not decisions:
        decisions = memory.search(
            project_id, None, kinds=["decision"], statuses=[CONFIRMED], limit=8
        )
    query_symbols = (
        intel.find_symbol(project_id, query_text, limit=5) if query_text else []
    )
    query_files = [item["file"] for item in query_symbols if item.get("file")]

    items = _dedupe(context.list_items(project_id, session_id=session_id, limit=300))
    item_files = [item.ref for item in items if item.kind == "file"]
    item_symbols = [item.ref for item in items if item.kind == "symbol"]
    item_tests = [item.ref for item in items if item.kind == "test"]
    item_notes = [
        item.summary or item.ref for item in items if item.kind == "note"
    ]

    requested_files = [str(value) for value in (files or [])]
    requested_symbols = [str(value) for value in (symbols or [])]
    step_files = (
        _task_step_files(db, Path(project.root_path), task.id, step_limit)
        if task is not None
        else []
    )
    root_path = Path(project.root_path)
    candidate_files = list(
        dict.fromkeys([*query_files, *requested_files, *step_files, *item_files])
    )
    all_files: list[str] = []
    missing_files: list[str] = []
    for candidate in candidate_files:
        absolute = Path(candidate)
        if not absolute.is_absolute():
            absolute = root_path / absolute
        if absolute.is_file():
            all_files.append(candidate)
        else:
            missing_files.append(candidate)
    if missing_files:
        gaps.append(
            "файлы не найдены (устаревший journal): "
            + ", ".join(missing_files[:5])
        )
    all_files = all_files[:12]
    all_symbols = list(
        dict.fromkeys(
            [
                *[item["id"] for item in query_symbols],
                *requested_symbols,
                *item_symbols,
            ]
        )
    )[:12]

    file_entries: list[dict[str, Any]] = []
    symbol_entries: list[dict[str, Any]] = []
    related_symbols: list[dict[str, Any]] = []
    for path in all_files:
        found = intel.file_symbols(project_id, path, limit=12)
        file_entries.append(
            {
                "path": path,
                "symbols": [item["id"] for item in found],
                "why": (
                    "query"
                    if path in query_files
                    else "step"
                    if path in step_files
                    else "touched"
                    if path in item_files
                    else "requested"
                ),
            }
        )
        for item in found[:4]:
            symbol_entries.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "kind": item["kind"],
                    "file": item["file"],
                    "lines": item["lines"],
                    "why": "file",
                }
            )

    for symbol_id in all_symbols:
        symbol = intel.get_symbol(project_id, symbol_id)
        if symbol is None:
            gaps.append(f"символ не найден: {symbol_id}")
            continue
        symbol_entries.append(
            {
                "id": symbol["id"],
                "name": symbol["name"],
                "kind": symbol["kind"],
                "file": symbol["file"],
                "lines": symbol["lines"],
                "why": (
                    "query"
                    if symbol_id in {item["id"] for item in query_symbols}
                    else "session"
                    if symbol_id in item_symbols
                    else "requested"
                ),
            }
        )
        for caller in intel.callers(project_id, symbol_id, limit=2):
            related_symbols.append(
                {
                    "id": caller.get("caller"),
                    "name": caller.get("caller_qualified"),
                    "file": caller.get("file"),
                    "line": caller.get("line"),
                    "why": "caller",
                }
            )
        for callee in intel.callees(project_id, symbol_id, limit=2):
            related_symbols.append(
                {
                    "id": callee.get("callee"),
                    "name": callee.get("callee_qualified"),
                    "file": callee.get("file"),
                    "line": callee.get("line"),
                    "why": "callee",
                }
            )

    # Уникализируем символы, сохраняя первый (более приоритетный) источник.
    seen_symbols: set[str] = set()
    unique_symbols: list[dict[str, Any]] = []
    for item in [*symbol_entries, *related_symbols]:
        symbol_id = str(item.get("id") or "")
        if not symbol_id or symbol_id in seen_symbols:
            continue
        seen_symbols.add(symbol_id)
        unique_symbols.append(item)
    priority = {"query": 0, "session": 1, "step": 2, "requested": 3, "file": 4, "caller": 5, "callee": 6}
    unique_symbols.sort(key=lambda item: priority.get(item.get("why"), 9))

    decisions_view = [_decision_view(item) for item in decisions]
    if not decisions_view:
        gaps.append("нет confirmed-решений: пакет не содержит 'почему так'")
    if not items:
        gaps.append("session journal пуст: файлы/символы не переданы")

    resolution = _resolution_rate(status)
    internal_resolution = _internal_resolution_rate(status)
    coverage = _coverage(status, changes)
    if status.get("stale"):
        gaps.append("индекс stale: перечитать код перед выводами")
    if internal_resolution is not None and internal_resolution < 0.5:
        gaps.append(
            f"низкий resolution_rate={internal_resolution}: связи неполные, "
            "код читать с диска"
        )
    if status.get("mode") == "docs":
        gaps.append("docs-режим: граф кода не применяется")

    must = {
        "project": {
            "name": project.name,
            "language": status.get("language"),
            "mode": status.get("mode", "code"),
            "coverage": coverage,
            "resolution_rate": resolution,
            "internal_resolution_rate": internal_resolution,
            "stale": bool(status.get("stale")),
        },
        "task": task_view,
        "constraints": [
            {
                "id": item.id,
                "statement": item.statement[:300],
                "source_ref": item.source_ref,
            }
            for item in constraints
        ],
        "open_questions": [_question_view(item) for item in questions[:6]],
    }

    budget = max(100, int(budget_tokens))
    limit_chars = budget * 4
    must_cost = _estimate(must)
    dropped: list[str] = []
    if must_cost > limit_chars:
        gaps.append(
            f"must_exceeds_budget: must={must_cost} tokens > budget={budget}"
        )

    pack: dict[str, Any] = {
        "must": must,
        "decisions": [],
        "files": [],
        "symbols": [],
        "tests": [],
        "notes": [],
        "gaps": gaps,
        "budget": {
            "limit_tokens": budget,
            "estimated_tokens": must_cost,
            "dropped": 0,
        },
    }
    used = must_cost

    def add_bucket(key: str, entries: list[dict[str, Any]], priority: str) -> None:
        nonlocal used
        for entry in entries:
            cost = _estimate(entry)
            if used + cost > limit_chars:
                dropped.append(f"{priority}:{entry.get('id') or entry.get('path')}")
                continue
            pack[key].append(entry)
            used += cost

    add_bucket("decisions", decisions_view, "decision")
    add_bucket("files", file_entries, "file")
    add_bucket("symbols", unique_symbols, "symbol")

    def add_scalar(key: str, values: list[str], priority: str) -> None:
        nonlocal used
        for value in values:
            cost = _estimate(value)
            if used + cost > limit_chars:
                dropped.append(f"{priority}:{value[:80]}")
                continue
            pack[key].append(value)
            used += cost

    add_scalar("tests", list(dict.fromkeys(item_tests))[:8], "test")
    add_scalar("notes", item_notes[:6], "note")

    pack["budget"] = {
        "limit_tokens": budget,
        "estimated_tokens": used,
        "dropped": len(dropped),
    }
    if dropped:
        pack["budget"]["dropped_refs"] = dropped[:20]
    pack["gaps"] = gaps

    quality_reasons: list[str] = []
    if must_cost > limit_chars:
        quality_reasons.append("must_exceeds_budget")
    if task_requested and task is None:
        quality_reasons.append("task_missing")
    if task is not None and task.acceptance:
        if not task_view or task_view.get("acceptance") != task.acceptance:
            quality_reasons.append("acceptance_missing")
    pack["quality"] = {
        "degraded": bool(quality_reasons),
        "reasons": quality_reasons,
    }
    return pack
