"""Долговременная память проекта.

Требования, которые закрывает этот слой:

* изоляция проектов на уровне запросов;
* различение подтверждённых фактов, гипотез и устаревших сведений;
* происхождение (source_type/source_ref) и временная актуальность
  (valid_from/valid_to);
* явное устаревание вместо удаления истории.

Graphiti/Neo4j сюда подключается позже как вторая реализация интерфейса
`MemoryStore`: контракт не зависит от SQLite.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence

from .storage import Database

CONFIRMED = "confirmed"
HYPOTHESIS = "hypothesis"
STALE = "stale"

_STATUSES = {CONFIRMED, HYPOTHESIS, STALE}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_symbol_ids(
    symbol_id: str | None,
    symbol_ids: Sequence[str] | None,
) -> tuple[str, ...]:
    """Нормализует связи: строки, без пустых и повторов."""
    if isinstance(symbol_ids, str):
        raise ValueError("symbol_ids должен быть последовательностью строк")
    raw: list[str] = []
    if symbol_id is not None:
        raw.append(symbol_id)
    raw.extend(symbol_ids or ())
    result: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            raise ValueError("symbol_id должен быть строкой")
        cleaned = value.strip()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return tuple(result)


@dataclass(frozen=True)
class Knowledge:
    id: str
    project_id: str
    kind: str
    statement: str
    status: str
    confidence: float
    source_type: str
    source_ref: str | None
    valid_from: str
    valid_to: str | None
    superseded_by: str | None
    created_at: str
    symbol_ids: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "kind": self.kind,
            "statement": self.statement,
            "status": self.status,
            "confidence": self.confidence,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "superseded_by": self.superseded_by,
            "created_at": self.created_at,
            "symbol_ids": list(self.symbol_ids),
            "meta": self.meta,
        }


class MemoryStore(Protocol):
    def add(self, project_id: str, statement: str, **kwargs: Any) -> Knowledge: ...

    def search(self, project_id: str, query: str | None = None, **kwargs: Any) -> list[Knowledge]: ...

    def mark_stale(self, project_id: str, knowledge_id: str, **kwargs: Any) -> Knowledge: ...


_TOKEN_RE = re.compile(r"[0-9a-zа-я]+", re.IGNORECASE)

# Небольшой расширяемый словарь: морфологию даёт trigram, синонимы — он.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "структура": ("каталог", "директория", "папка", "layout", "tree"),
    "каталог": ("структура", "директория", "папка"),
    "память": ("memory", "знания", "knowledge"),
    "тест": ("pytest", "проверка", "testing"),
    "сборка": ("build", "gradle", "maven"),
    "кэш": ("cache", "ttl"),
}


def _fts_query(text: str) -> str | None:
    """Строит FTS5-запрос: ё→е, слова от 3 символов, OR + синонимы."""
    normalized = (text or "").lower().replace("ё", "е")
    tokens = [token for token in _TOKEN_RE.findall(normalized) if len(token) >= 3]
    if not tokens:
        return None
    terms: list[str] = []
    for token in tokens[:5]:
        terms.append(f'"{token}"')
        for synonym in SYNONYMS.get(token, ()):
            terms.append(f'"{synonym}"')
    return " OR ".join(dict.fromkeys(terms))


class SqliteMemory:
    """Реализация поверх той же базы, что и состояние задач."""

    name = "sqlite"

    def __init__(self, db: Database) -> None:
        self.db = db

    # ── запись ──────────────────────────────────────────────────────────
    def add(
        self,
        project_id: str,
        statement: str,
        *,
        kind: str = "fact",
        status: str = HYPOTHESIS,
        confidence: float | None = None,
        source_type: str = "agent",
        source_ref: str | None = None,
        valid_from: str | None = None,
        meta: dict[str, Any] | None = None,
        symbol_id: str | None = None,
        symbol_ids: Sequence[str] | None = None,
        knowledge_id: str | None = None,
    ) -> Knowledge:
        self._require_project(project_id)
        if status not in _STATUSES:
            raise ValueError(f"неизвестный статус знания: {status}")
        if not statement.strip():
            raise ValueError("пустое утверждение нельзя сохранить")
        if confidence is None:
            # Подтверждённое человеком/кодом/тестом знание увереннее гипотезы агента.
            confidence = 0.9 if status == CONFIRMED else 0.5
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence должен быть в диапазоне 0..1")

        knowledge_id = knowledge_id or f"kn_{uuid.uuid4().hex[:12]}"
        created_at = _now()
        links = _clean_symbol_ids(symbol_id, symbol_ids)
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO knowledge(id, project_id, kind, statement, status, confidence, "
                "source_type, source_ref, valid_from, valid_to, superseded_by, created_at, meta_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                (
                    knowledge_id,
                    project_id,
                    kind,
                    statement.strip(),
                    status,
                    confidence,
                    source_type,
                    source_ref,
                    valid_from or created_at,
                    created_at,
                    json.dumps(meta or {}, ensure_ascii=False, sort_keys=True),
                ),
            )
            for linked_symbol in links:
                cur.execute(
                    "INSERT OR IGNORE INTO knowledge_symbols"
                    "(knowledge_id, project_id, symbol_id, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (knowledge_id, project_id, linked_symbol, created_at),
                )
        return self.get(project_id, knowledge_id)

    def mark_stale(
        self,
        project_id: str,
        knowledge_id: str,
        *,
        superseded_by: str | None = None,
        reason: str | None = None,
    ) -> Knowledge:
        current = self.get(project_id, knowledge_id)
        meta = dict(current.meta)
        if reason:
            meta["stale_reason"] = reason
        with self.db.transaction() as cur:
            cur.execute(
                "UPDATE knowledge SET status = ?, valid_to = ?, superseded_by = ?, "
                "meta_json = ? WHERE id = ? AND project_id = ?",
                (
                    STALE,
                    _now(),
                    superseded_by,
                    json.dumps(meta, ensure_ascii=False, sort_keys=True),
                    knowledge_id,
                    project_id,
                ),
            )
        return self.get(project_id, knowledge_id)

    def supersede(
        self,
        project_id: str,
        knowledge_id: str,
        statement: str,
        **kwargs: Any,
    ) -> Knowledge:
        old = self.get(project_id, knowledge_id)
        if "symbol_id" not in kwargs and "symbol_ids" not in kwargs:
            kwargs["symbol_ids"] = old.symbol_ids
        replacement = self.add(project_id, statement, **kwargs)
        self.mark_stale(project_id, knowledge_id, superseded_by=replacement.id)
        return replacement

    # ── чтение ──────────────────────────────────────────────────────────
    def get(self, project_id: str, knowledge_id: str) -> Knowledge:
        row = self.db.conn.execute(
            "SELECT * FROM knowledge WHERE id = ? AND project_id = ?",
            (knowledge_id, project_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"знание не найдено в проекте {project_id}: {knowledge_id}")
        symbols = self._symbol_map(project_id, [knowledge_id])
        return self._row(row, symbols.get(knowledge_id, ()))

    def find_by_decision(
        self,
        project_id: str,
        decision_id: str,
        *,
        include_stale: bool = False,
    ) -> Knowledge | None:
        """Активное знание с данным `meta.decision_id`, если оно есть."""
        self._require_project(project_id)
        decision_id = decision_id.strip()
        if not decision_id:
            return None
        clauses = [
            "project_id = ?",
            "json_extract(meta_json, '$.decision_id') = ?",
        ]
        params: list[Any] = [project_id, decision_id]
        if not include_stale:
            clauses.append("status <> ?")
            params.append(STALE)
        row = self.db.conn.execute(
            "SELECT * FROM knowledge WHERE " + " AND ".join(clauses)
            + " ORDER BY created_at DESC, rowid DESC LIMIT 1",
            params,
        ).fetchone()
        if row is None:
            return None
        symbols = self._symbol_map(project_id, [row["id"]])
        return self._row(row, symbols.get(row["id"], ()))

    def search(
        self,
        project_id: str,
        query: str | None = None,
        *,
        kinds: Sequence[str] | None = None,
        statuses: Sequence[str] | None = None,
        symbol_id: str | None = None,
        decision_id: str | None = None,
        source_ref: str | None = None,
        limit: int = 10,
        include_stale: bool = False,
    ) -> list[Knowledge]:
        """Поиск только внутри проекта. Никакого «глобального» режима нет."""
        self._require_project(project_id)
        limit = max(1, min(limit, 100))

        clauses = ["knowledge.project_id = ?"]
        params: list[Any] = [project_id]

        if not include_stale:
            clauses.append("knowledge.status <> ?")
            params.append(STALE)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"knowledge.status IN ({placeholders})")
            params.extend(statuses)
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"knowledge.kind IN ({placeholders})")
            params.extend(kinds)
        if symbol_id:
            clauses.append(
                "knowledge.id IN (SELECT knowledge_id FROM knowledge_symbols "
                "WHERE project_id = ? AND symbol_id = ?)"
            )
            params.extend([project_id, symbol_id.strip()])
        if decision_id:
            clauses.append("json_extract(knowledge.meta_json, '$.decision_id') = ?")
            params.append(decision_id.strip())
        if source_ref:
            clauses.append("knowledge.source_ref LIKE ?")
            params.append(f"%{source_ref.strip()}%")

        rows: list[Any] | None = None
        fts_query = _fts_query(query) if query else None
        if fts_query and getattr(self.db, "fts_enabled", False):
            try:
                rows = self.db.conn.execute(
                    "SELECT knowledge.* FROM knowledge_fts "
                    "JOIN knowledge ON knowledge.rowid = knowledge_fts.rowid "
                    "WHERE knowledge_fts MATCH ? AND "
                    + " AND ".join(clauses)
                    + " ORDER BY bm25(knowledge_fts), knowledge.confidence DESC, "
                    "knowledge.created_at DESC LIMIT ?",
                    [fts_query, *params, limit],
                ).fetchall()
            except sqlite3.OperationalError:
                rows = None

        if rows is None:
            if query:
                tokens = [token for token in query.split() if token]
                for token in tokens[:5]:
                    clauses.append(
                        "(knowledge.statement LIKE ? OR knowledge.kind LIKE ?)"
                    )
                    params.extend([f"%{token}%", f"%{token}%"])
            params.append(limit)
            rows = self.db.conn.execute(
                "SELECT knowledge.* FROM knowledge WHERE " + " AND ".join(clauses)
                + " ORDER BY knowledge.confidence DESC, knowledge.created_at DESC "
                "LIMIT ?",
                params,
            ).fetchall()

        symbols = self._symbol_map(project_id, [row["id"] for row in rows])
        return [self._row(row, symbols.get(row["id"], ())) for row in rows]

    def count_for_symbol(
        self,
        project_id: str,
        symbol_id: str,
        *,
        include_stale: bool = False,
    ) -> int:
        """Сколько знаний привязано к символу, без ограничения выдачи."""
        self._require_project(project_id)
        symbol_id = symbol_id.strip()
        if not symbol_id:
            return 0
        clauses = [
            "project_id = ?",
            "id IN (SELECT knowledge_id FROM knowledge_symbols "
            "WHERE project_id = ? AND symbol_id = ?)",
        ]
        params: list[Any] = [project_id, project_id, symbol_id]
        if not include_stale:
            clauses.append("status <> ?")
            params.append(STALE)
        row = self.db.conn.execute(
            "SELECT COUNT(*) AS n FROM knowledge WHERE " + " AND ".join(clauses),
            params,
        ).fetchone()
        return int(row["n"])

    def stats(self, project_id: str) -> dict[str, int]:
        self._require_project(project_id)
        rows = self.db.conn.execute(
            "SELECT status, COUNT(*) AS n FROM knowledge WHERE project_id = ? GROUP BY status",
            (project_id,),
        ).fetchall()
        return {row["status"]: row["n"] for row in rows}

    # ── служебное ───────────────────────────────────────────────────────
    def _require_project(self, project_id: str) -> None:
        row = self.db.conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"проект не найден: {project_id}")

    def _symbol_map(
        self,
        project_id: str,
        knowledge_ids: Sequence[str],
    ) -> dict[str, tuple[str, ...]]:
        ids = list(knowledge_ids)
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self.db.conn.execute(
            "SELECT knowledge_id, symbol_id FROM knowledge_symbols "
            f"WHERE project_id = ? AND knowledge_id IN ({placeholders}) "
            "ORDER BY knowledge_id, symbol_id",
            [project_id, *ids],
        ).fetchall()
        result: dict[str, list[str]] = {}
        for row in rows:
            result.setdefault(row["knowledge_id"], []).append(row["symbol_id"])
        return {key: tuple(value) for key, value in result.items()}

    @staticmethod
    def _row(row: Any, symbol_ids: tuple[str, ...] = ()) -> Knowledge:
        return Knowledge(
            id=row["id"],
            project_id=row["project_id"],
            kind=row["kind"],
            statement=row["statement"],
            status=row["status"],
            confidence=row["confidence"],
            source_type=row["source_type"],
            source_ref=row["source_ref"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            superseded_by=row["superseded_by"],
            created_at=row["created_at"],
            symbol_ids=symbol_ids,
            meta=json.loads(row["meta_json"] or "{}"),
        )
