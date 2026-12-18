"""SQLite-хранилище: подключение, схема, транзакции.

Одна база на инсталляцию, все таблицы привязаны к project_id. Изоляция
проектов обеспечивается на уровне запросов и внешних ключей, а не соглашением
в промпте.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    root_path  TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    goal            TEXT NOT NULL,
    acceptance      TEXT,
    status          TEXT NOT NULL,
    max_attempts    INTEGER NOT NULL DEFAULT 3,
    max_total_steps INTEGER NOT NULL DEFAULT 200,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, created_at);

CREATE TABLE IF NOT EXISTS steps (
    id              TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    title           TEXT NOT NULL,
    kind            TEXT NOT NULL,
    status          TEXT NOT NULL,
    input_json      TEXT NOT NULL DEFAULT '{}',
    output_json     TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL DEFAULT 3,
    idempotency_key TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT,
    error           TEXT,
    UNIQUE (task_id, idempotency_key),
    UNIQUE (task_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_steps_task_status ON steps(task_id, status);

CREATE TABLE IF NOT EXISTS task_results (
    id              TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    summary         TEXT NOT NULL,
    result_json     TEXT NOT NULL DEFAULT '{}',
    acceptance_met  INTEGER CHECK (acceptance_met IN (0, 1) OR acceptance_met IS NULL),
    acceptance_note TEXT,
    outcome         TEXT NOT NULL DEFAULT 'done',
    author          TEXT NOT NULL DEFAULT 'agent',
    source          TEXT NOT NULL DEFAULT 'mcp',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_results_task
    ON task_results(task_id, created_at DESC);

CREATE TABLE IF NOT EXISTS context_checkpoints (
    id             TEXT PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id     TEXT,
    task_id        TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    epoch          INTEGER NOT NULL DEFAULT 1,
    summary        TEXT NOT NULL DEFAULT '',
    state_json     TEXT NOT NULL DEFAULT '{}',
    token_estimate INTEGER,
    source         TEXT NOT NULL DEFAULT 'agent',
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_context_checkpoints_project
    ON context_checkpoints(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS context_items (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id    TEXT,
    checkpoint_id TEXT REFERENCES context_checkpoints(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL,
    ref           TEXT NOT NULL,
    summary       TEXT,
    hash          TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_context_items_project
    ON context_items(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_context_items_session
    ON context_items(project_id, session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS step_dependencies (
    step_id    TEXT NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    depends_on TEXT NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    PRIMARY KEY (step_id, depends_on)
);

CREATE TABLE IF NOT EXISTS artifacts (
    id         TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    step_id    TEXT REFERENCES steps(id) ON DELETE SET NULL,
    kind       TEXT NOT NULL,
    path       TEXT NOT NULL,
    checksum   TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_task ON artifacts(task_id);

CREATE TABLE IF NOT EXISTS checkpoints (
    id         TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    step_id    TEXT REFERENCES steps(id) ON DELETE SET NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_task ON checkpoints(task_id, created_at);

CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    step_id      TEXT REFERENCES steps(id) ON DELETE SET NULL,
    type         TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, id);

-- ── Индекс кода ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS code_files (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path       TEXT NOT NULL,
    language   TEXT NOT NULL,
    module     TEXT,
    hash       TEXT NOT NULL,
    size       INTEGER,
    mtime      REAL,
    indexed_at TEXT NOT NULL,
    PRIMARY KEY (project_id, path)
);

CREATE TABLE IF NOT EXISTS code_symbols (
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    symbol_id      TEXT NOT NULL,
    language       TEXT NOT NULL,
    kind           TEXT NOT NULL,
    name           TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    owner_id       TEXT,
    signature      TEXT,
    file_path      TEXT NOT NULL,
    start_line     INTEGER NOT NULL,
    end_line       INTEGER NOT NULL,
    module         TEXT,
    modifiers      TEXT,
    PRIMARY KEY (project_id, symbol_id)
);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON code_symbols(project_id, name);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON code_symbols(project_id, file_path);
CREATE INDEX IF NOT EXISTS idx_symbols_owner ON code_symbols(project_id, owner_id);

CREATE TABLE IF NOT EXISTS code_calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    caller_id    TEXT NOT NULL,
    callee_id    TEXT,
    callee_hint  TEXT,
    resolution   TEXT NOT NULL,
    dispatch     TEXT,
    file_path    TEXT NOT NULL,
    line         INTEGER NOT NULL,
    column_no    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_calls_caller ON code_calls(project_id, caller_id);
CREATE INDEX IF NOT EXISTS idx_calls_callee ON code_calls(project_id, callee_id);

CREATE TABLE IF NOT EXISTS code_relations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    from_id    TEXT NOT NULL,
    to_id      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    file_path  TEXT,
    line       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_relations_from ON code_relations(project_id, from_id, kind);
CREATE INDEX IF NOT EXISTS idx_relations_to ON code_relations(project_id, to_id, kind);

CREATE TABLE IF NOT EXISTS index_meta (
    project_id       TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    language         TEXT NOT NULL,
    adapter          TEXT NOT NULL,
    root             TEXT NOT NULL,
    indexed_at       TEXT NOT NULL,
    files            INTEGER NOT NULL,
    symbols          INTEGER NOT NULL,
    calls            INTEGER NOT NULL,
    unresolved_calls INTEGER NOT NULL,
    stale            INTEGER NOT NULL DEFAULT 0,
    meta_json        TEXT NOT NULL DEFAULT '{}'
);

-- ── Долговременные знания ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS knowledge (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL,
    statement     TEXT NOT NULL,
    status        TEXT NOT NULL,
    confidence    REAL NOT NULL DEFAULT 1.0,
    source_type   TEXT NOT NULL,
    source_ref    TEXT,
    valid_from    TEXT NOT NULL,
    valid_to      TEXT,
    superseded_by TEXT,
    created_at    TEXT NOT NULL,
    meta_json     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_knowledge_project ON knowledge(project_id, status);
CREATE INDEX IF NOT EXISTS idx_knowledge_kind ON knowledge(project_id, kind);

-- Связь знаний с символами кода. Намеренно без FK на code_symbols:
-- переиндексация заменяет символы, а история знаний должна сохраняться.
CREATE TABLE IF NOT EXISTS knowledge_symbols (
    knowledge_id TEXT NOT NULL REFERENCES knowledge(id) ON DELETE CASCADE,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    symbol_id    TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (knowledge_id, symbol_id)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_symbols_symbol
    ON knowledge_symbols(project_id, symbol_id);
"""

# FTS5-таблица и триггеры создаются отдельно: trigram может быть недоступен,
# тогда Database падает на unicode61, а поиск — на LIKE.
FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS knowledge_fts_ai AFTER INSERT ON knowledge BEGIN
    INSERT INTO knowledge_fts(
        rowid, knowledge_id, project_id, statement, kind, source_ref, decision_id
    ) VALUES (
        new.rowid, new.id, new.project_id,
        replace(replace(new.statement, 'ё', 'е'), 'Ё', 'Е'),
        new.kind, coalesce(new.source_ref, ''),
        json_extract(new.meta_json, '$.decision_id')
    );
END;

CREATE TRIGGER IF NOT EXISTS knowledge_fts_ad AFTER DELETE ON knowledge BEGIN
    DELETE FROM knowledge_fts WHERE rowid = old.rowid;
END;

CREATE TRIGGER IF NOT EXISTS knowledge_fts_au AFTER UPDATE ON knowledge BEGIN
    DELETE FROM knowledge_fts WHERE rowid = old.rowid;
    INSERT INTO knowledge_fts(
        rowid, knowledge_id, project_id, statement, kind, source_ref, decision_id
    ) VALUES (
        new.rowid, new.id, new.project_id,
        replace(replace(new.statement, 'ё', 'е'), 'Ё', 'Е'),
        new.kind, coalesce(new.source_ref, ''),
        json_extract(new.meta_json, '$.decision_id')
    );
END;
"""


class _LockedCursor:
    """Курсор, который берёт блокировку БД на каждое чтение строк."""

    def __init__(self, cursor: sqlite3.Cursor, lock: threading.RLock) -> None:
        self._cursor = cursor
        self._lock = lock

    def fetchone(self) -> Any:
        with self._lock:
            return self._cursor.fetchone()

    def fetchall(self) -> list[Any]:
        with self._lock:
            return self._cursor.fetchall()

    def fetchmany(self, size: int | None = None) -> list[Any]:
        with self._lock:
            if size is None:
                return self._cursor.fetchmany()
            return self._cursor.fetchmany(size)

    def __iter__(self):
        with self._lock:
            return iter(self._cursor.fetchall())

    def __getattr__(self, name: str) -> Any:
        with self._lock:
            return getattr(self._cursor, name)


class _LockedConnection:
    """Прокси соединения: прямые запросы не обходят блокировку транзакций.

    Обработчики параллельных шагов получают ``db``/``repo`` и могут читать
    через ``db.conn``, пока другой поток держит транзакцию. Без общей
    блокировки такой запрос попадал бы внутрь чужой транзакции.
    """

    def __init__(self, db: "Database") -> None:
        self._db = db

    def execute(self, sql: str, parameters: Any = ()) -> _LockedCursor:
        with self._db._lock:
            cursor = self._db._conn.execute(sql, parameters)
        return _LockedCursor(cursor, self._db._lock)

    def executemany(self, sql: str, parameters: Any) -> _LockedCursor:
        with self._db._lock:
            cursor = self._db._conn.executemany(sql, parameters)
        return _LockedCursor(cursor, self._db._lock)

    def executescript(self, sql: str) -> _LockedCursor:
        with self._db._lock:
            cursor = self._db._conn.executescript(sql)
        return _LockedCursor(cursor, self._db._lock)

    def cursor(self) -> _LockedCursor:
        with self._db._lock:
            return _LockedCursor(self._db._conn.cursor(), self._db._lock)

    def commit(self) -> None:
        with self._db._lock:
            self._db._conn.commit()

    def rollback(self) -> None:
        with self._db._lock:
            self._db._conn.rollback()

    def __enter__(self) -> "_LockedConnection":
        self._db._lock.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is None:
                self._db._conn.commit()
            else:
                self._db._conn.rollback()
        finally:
            self._db._lock.release()

    def __getattr__(self, name: str) -> Any:
        with self._db._lock:
            return getattr(self._db._conn, name)


class Database:
    """Тонкая обёртка над sqlite3 с явными транзакциями."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        # Один файл — много потоков-исполнителей: транзакции и прямые запросы
        # к соединению сериализуются, чтобы не попадать в чужую транзакцию.
        self._lock = threading.RLock()
        self._conn_proxy = _LockedConnection(self)
        self.fts_enabled = False
        self._migrate()

    @property
    def conn(self) -> _LockedConnection:
        return self._conn_proxy

    def _migrate(self) -> None:
        self._conn.executescript(SCHEMA)
        self._ensure_code_file_mtime()
        row = self._conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        try:
            old_version = int(row["value"]) if row is not None else 0
        except (TypeError, ValueError):
            old_version = 0
        self._ensure_fts(old_version)
        self._conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )

    def _ensure_code_file_mtime(self) -> None:
        """Добавляет mtime в старые БД: без него нельзя пропускать хэширование."""
        columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(code_files)")
        }
        if "mtime" not in columns:
            self._conn.execute("ALTER TABLE code_files ADD COLUMN mtime REAL")

    def _ensure_fts(self, old_version: int) -> None:
        """Создаёт FTS5-таблицу и триггеры; trigram с фоллбэком на unicode61."""
        existed = (
            self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_fts'"
            ).fetchone()
            is not None
        )
        if not existed:
            for tokenizer in ("trigram", "unicode61 remove_diacritics 2"):
                try:
                    self._conn.execute(
                        "CREATE VIRTUAL TABLE knowledge_fts USING fts5("
                        "knowledge_id UNINDEXED, project_id UNINDEXED, "
                        "statement, kind, source_ref, decision_id, "
                        f"tokenize='{tokenizer}')"
                    )
                    self.fts_enabled = True
                    break
                except sqlite3.OperationalError:
                    continue
        else:
            self.fts_enabled = True
        if not self.fts_enabled:
            return

        self._conn.executescript(FTS_TRIGGERS)
        if old_version < SCHEMA_VERSION or not existed:
            # Индекс не заполняется триггерами для уже существующих строк.
            self._conn.execute("DELETE FROM knowledge_fts")
            self._conn.execute(
                "INSERT INTO knowledge_fts("
                "rowid, knowledge_id, project_id, statement, kind, source_ref, decision_id"
                ") SELECT rowid, id, project_id, "
                "replace(replace(statement, 'ё', 'е'), 'Ё', 'Е'), kind, "
                "coalesce(source_ref, ''), json_extract(meta_json, '$.decision_id') "
                "FROM knowledge"
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                yield cursor
            except BaseException:
                cursor.execute("ROLLBACK")
                raise
            else:
                cursor.execute("COMMIT")
            finally:
                cursor.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
