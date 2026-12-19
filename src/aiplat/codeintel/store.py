"""Сохранение индекса кода в SQLite.

Полная замена и частичное обновление файлов выполняются в одной транзакции:
частично обновлённый граф опаснее отсутствующего, потому что агент примет его
за истину. Частичный путь разрешён только при неизменном наборе символов.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..storage import Database
from .models import CodeRelation, CodeSymbol, IndexMeta, IndexPayload

SOURCE_SUFFIXES = {".java"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CodeIndexRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def replace(
        self,
        project_id: str,
        payload: IndexPayload,
        *,
        requested_source_roots: list[str] | None = None,
        classpath_override: list[str] | None = None,
    ) -> IndexMeta:
        """Полностью заменить индекс проекта в одной транзакции.

        ``classpath_override`` задаёт точный набор путей: пустой список
        очищает сохранённый classpath, ``None`` — оставляет прежнее
        поведение (payload или предыдущее значение).
        """
        self._require_project(project_id)
        timestamp = _now()

        with self.db.transaction() as cur:
            for table in ("code_files", "code_symbols", "code_calls", "code_relations"):
                cur.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))

            self._insert_payload(cur, project_id, payload, timestamp)
            self._write_meta(
                cur,
                project_id,
                payload,
                timestamp,
                requested_source_roots=requested_source_roots,
                classpath_override=classpath_override,
            )

        meta = self.meta(project_id)
        assert meta is not None
        return meta

    def replace_files(
        self,
        project_id: str,
        payload: IndexPayload,
        file_paths: list[str],
    ) -> IndexMeta:
        """Атомарно заменить строки только перечисленных файлов.

        Вызывающий обязан гарантировать, что набор символов в этих файлах не
        изменился: иначе рёбра из неизменённых файлов могут устареть. Это
        предусловие проверяется в сервисе до вызова.
        """
        self._require_project(project_id)
        paths = sorted({path for path in file_paths if path})
        if not paths:
            raise ValueError("replace_files требует хотя бы один файл")

        timestamp = _now()
        placeholders = ",".join("?" for _ in paths)
        previous = self.meta(project_id)

        with self.db.transaction() as cur:
            cur.execute(
                f"DELETE FROM code_files WHERE project_id = ? AND path IN ({placeholders})",
                (project_id, *paths),
            )
            cur.execute(
                f"DELETE FROM code_symbols WHERE project_id = ? AND file_path IN ({placeholders})",
                (project_id, *paths),
            )
            cur.execute(
                f"DELETE FROM code_calls WHERE project_id = ? AND file_path IN ({placeholders})",
                (project_id, *paths),
            )
            from_ids = [f"file:{path}" for path in paths]
            from_placeholders = ",".join("?" for _ in from_ids)
            cur.execute(
                "DELETE FROM code_relations WHERE project_id = ? AND "
                f"(file_path IN ({placeholders}) OR from_id IN ({from_placeholders}))",
                (project_id, *paths, *from_ids),
            )

            self._insert_payload(cur, project_id, payload, timestamp)
            self._write_meta(
                cur,
                project_id,
                payload,
                timestamp,
                previous_extra=previous.extra if previous else None,
                scopes=previous.extra.get("scopes") if previous else None,
            )

        meta = self.meta(project_id)
        assert meta is not None
        return meta

    def symbols(self, project_id: str) -> list[CodeSymbol]:
        """Все символы проекта в стабильном порядке.

        Нужны для контекста частичной переиндексации: адаптер не должен
        перечитывать неизменённые файлы, чтобы разрешать межфайловые ссылки.
        """
        rows = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE project_id = ? ORDER BY file_path, start_line, symbol_id",
            (project_id,),
        ).fetchall()
        return [
            CodeSymbol(
                id=row["symbol_id"],
                language=row["language"],
                kind=row["kind"],
                name=row["name"],
                qualified_name=row["qualified_name"],
                owner_id=row["owner_id"],
                signature=row["signature"],
                file_path=row["file_path"],
                start_line=row["start_line"],
                end_line=row["end_line"],
                module=row["module"],
                modifiers=row["modifiers"],
            )
            for row in rows
        ]

    def relations(
        self,
        project_id: str,
        *,
        files: list[str] | None = None,
    ) -> list[CodeRelation]:
        """Связи проекта; при ``files`` — только из перечисленных файлов."""
        query = "SELECT * FROM code_relations WHERE project_id = ?"
        params: list[object] = [project_id]
        if files is not None:
            paths = sorted({path for path in files if path})
            if not paths:
                return []
            placeholders = ",".join("?" for _ in paths)
            query += f" AND file_path IN ({placeholders})"
            params.extend(paths)
        rows = self.db.conn.execute(query, params).fetchall()
        return [
            CodeRelation(
                from_id=row["from_id"],
                to_id=row["to_id"],
                kind=row["kind"],
                file_path=row["file_path"],
                line=row["line"],
            )
            for row in rows
        ]

    def _insert_payload(
        self,
        cur: Any,
        project_id: str,
        payload: IndexPayload,
        timestamp: str,
    ) -> None:
        root_row = cur.execute(
            "SELECT root_path FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        root = Path(root_row["root_path"]) if root_row is not None else None
        for file in payload.files:
            relative = file.get("path")
            mtime: float | None = None
            size = file.get("size")
            if relative and root is not None:
                try:
                    stat = (root / str(relative)).stat()
                except OSError:
                    stat = None
                if stat is not None:
                    mtime = stat.st_mtime
                    if size is None:
                        size = stat.st_size
            cur.execute(
                "INSERT INTO code_files(project_id, path, language, module, hash, size, mtime, indexed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    relative,
                    file.get("language") or payload.language,
                    file.get("module"),
                    file.get("hash") or "",
                    size,
                    mtime,
                    timestamp,
                ),
            )

        for symbol in payload.symbols:
            cur.execute(
                "INSERT OR REPLACE INTO code_symbols(project_id, symbol_id, language, kind, name, "
                "qualified_name, owner_id, signature, file_path, start_line, end_line, module, modifiers) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    symbol.id,
                    symbol.language,
                    symbol.kind,
                    symbol.name,
                    symbol.qualified_name,
                    symbol.owner_id,
                    symbol.signature,
                    symbol.file_path,
                    symbol.start_line,
                    symbol.end_line,
                    symbol.module,
                    symbol.modifiers,
                ),
            )

        for call in payload.calls:
            cur.execute(
                "INSERT INTO code_calls(project_id, caller_id, callee_id, callee_hint, resolution, "
                "dispatch, file_path, line, column_no) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    call.caller_id,
                    call.callee_id,
                    call.callee_hint,
                    call.resolution,
                    call.dispatch,
                    call.file_path,
                    call.line,
                    call.column,
                ),
            )

        for relation in payload.relations:
            cur.execute(
                "INSERT INTO code_relations(project_id, from_id, to_id, kind, file_path, line) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    relation.from_id,
                    relation.to_id,
                    relation.kind,
                    relation.file_path,
                    relation.line,
                ),
            )

    def _write_meta(
        self,
        cur: Any,
        project_id: str,
        payload: IndexPayload,
        timestamp: str,
        *,
        previous_extra: dict[str, Any] | None = None,
        requested_source_roots: list[str] | None = None,
        scopes: list[dict[str, Any]] | None = None,
        classpath_override: list[str] | None = None,
    ) -> None:
        counts = cur.execute(
            "SELECT COUNT(*) AS files FROM code_files WHERE project_id = ?", (project_id,)
        ).fetchone()
        symbols = cur.execute(
            "SELECT COUNT(*) AS symbols FROM code_symbols WHERE project_id = ?", (project_id,)
        ).fetchone()
        calls = cur.execute(
            "SELECT COUNT(*) AS calls, "
            "COALESCE(SUM(CASE WHEN resolution = 'exact' THEN 1 ELSE 0 END), 0) AS exact, "
            "COALESCE(SUM(CASE WHEN resolution = 'external' THEN 1 ELSE 0 END), 0) AS external "
            "FROM code_calls WHERE project_id = ?",
            (project_id,),
        ).fetchone()

        previous_extra = previous_extra or {}
        mode = payload.mode or previous_extra.get("mode", "code")
        if scopes is None:
            if payload.scopes:
                scopes = [dict(item) for item in payload.scopes]
            elif mode == "docs":
                scopes = []
            else:
                scopes = [
                    {
                        "language": payload.language,
                        "roots": list(payload.source_roots),
                        "suffixes": list(payload.source_suffixes or []),
                    }
                ]
        extra = {
            "diagnostics": len(payload.diagnostics),
            "diagnostics_detail": _diagnostics_detail(payload.diagnostics),
            "external_calls": int(calls["external"]),
            "note": payload.note if payload.note is not None else previous_extra.get("note"),
            "mode": mode,
            "applicable": mode != "docs",
            "source_roots": payload.source_roots or previous_extra.get("source_roots", []),
            "scopes": scopes,
            "classpath": (
                [str(item) for item in classpath_override]
                if classpath_override is not None
                else (payload.classpath or previous_extra.get("classpath", []))
            ),
            "watch_dirs": payload.watch_dirs or previous_extra.get("watch_dirs", []),
            "watch_names": payload.watch_names or previous_extra.get("watch_names", []),
            "suffixes": (
                payload.source_suffixes
                or previous_extra.get("suffixes")
                or sorted(SOURCE_SUFFIXES)
            ),
        }
        if requested_source_roots is not None:
            extra["requested_source_roots"] = list(requested_source_roots)
        elif "requested_source_roots" in previous_extra:
            extra["requested_source_roots"] = previous_extra["requested_source_roots"]

        cur.execute(
            "INSERT INTO index_meta(project_id, language, adapter, root, indexed_at, files, symbols, "
            "calls, unresolved_calls, stale, meta_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?) "
            "ON CONFLICT(project_id) DO UPDATE SET language = excluded.language, "
            "adapter = excluded.adapter, root = excluded.root, indexed_at = excluded.indexed_at, "
            "files = excluded.files, symbols = excluded.symbols, calls = excluded.calls, "
            "unresolved_calls = excluded.unresolved_calls, stale = 0, meta_json = excluded.meta_json",
            (
                project_id,
                payload.language,
                payload.adapter,
                payload.root,
                timestamp,
                counts["files"],
                symbols["symbols"],
                calls["calls"],
                calls["calls"] - calls["exact"],
                _json(extra),
            ),
        )

    def meta(self, project_id: str) -> IndexMeta | None:
        row = self.db.conn.execute(
            "SELECT * FROM index_meta WHERE project_id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return None
        return IndexMeta(
            project_id=row["project_id"],
            language=row["language"],
            adapter=row["adapter"],
            root=row["root"],
            indexed_at=row["indexed_at"],
            files=row["files"],
            symbols=row["symbols"],
            calls=row["calls"],
            unresolved_calls=row["unresolved_calls"],
            stale=bool(row["stale"]),
            extra=_json_load(row["meta_json"]),
        )

    def changed_files(self, project_id: str, *, include_new: bool = True) -> dict[str, list[str]]:
        """Сравнивает индекс с диском: изменённые, удалённые и новые файлы."""
        rows = self.db.conn.execute(
            "SELECT path, hash, size, mtime FROM code_files WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        stored = {row["path"]: row["hash"] for row in rows}

        project_row = self.db.conn.execute(
            "SELECT root_path FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if project_row is None:
            raise KeyError(f"проект не найден: {project_id}")
        root = Path(project_row["root_path"])

        changed: list[str] = []
        deleted: list[str] = []
        refreshed: list[tuple[float, int, str, str]] = []
        for row in rows:
            path = row["path"]
            digest = row["hash"]
            absolute = root / path
            try:
                stat = absolute.stat()
            except OSError:
                deleted.append(path)
                continue
            if not absolute.is_file():
                deleted.append(path)
                continue

            # Быстрый путь: размер и mtime не менялись — файл не читаем.
            # mtime NULL (старые БД) и любое расхождение требуют хэширования.
            same_stat = (
                row["mtime"] is not None
                and row["size"] is not None
                and stat.st_size == row["size"]
                and stat.st_mtime == row["mtime"]
            )
            if same_stat:
                continue

            try:
                current = _hash_file(absolute)
            except OSError:
                deleted.append(path)
                continue
            if current != digest:
                changed.append(path)
            else:
                # Содержимое то же, но stat изменился (touch, копирование):
                # обновляем метаданные, чтобы следующий вызов не хэшировал.
                refreshed.append((stat.st_mtime, stat.st_size, project_id, path))

        if refreshed:
            with self.db.transaction() as cur:
                cur.executemany(
                    "UPDATE code_files SET mtime = ?, size = ? "
                    "WHERE project_id = ? AND path = ?",
                    refreshed,
                )

        added: list[str] = []
        if include_new:
            meta_row = self.db.conn.execute(
                "SELECT meta_json FROM index_meta WHERE project_id = ?", (project_id,)
            ).fetchone()
            extra = _json_load(meta_row["meta_json"]) if meta_row else {}
            # Сканируем только фактические области каждого адаптера: у polyglot
            # они могут различаться, и объединение корней давало ложный stale.
            scopes = extra.get("scopes")
            if isinstance(scopes, list) and scopes:
                for scope in scopes:
                    if not isinstance(scope, dict):
                        continue
                    scan_roots = scope.get("roots")
                    if scan_roots is None:
                        scan_roots = ["."]
                    suffixes = set(scope.get("suffixes") or [])
                    if not suffixes:
                        continue
                    self._scan_added(
                        root, scan_roots, suffixes, stored, added
                    )
            elif scopes == [] and "scopes" in extra:
                # docs-режим: исходников нет, сканировать нечего.
                pass
            else:
                # Индексы, созданные до появления scopes: прежнее поведение.
                scan_roots = extra.get("source_roots") or ["."]
                suffixes = set(extra.get("suffixes") or SOURCE_SUFFIXES)
                self._scan_added(root, scan_roots, suffixes, stored, added)

            for relative in _new_watched_files(root, extra, stored):
                if relative not in added:
                    added.append(relative)

        # Не пишем UPDATE на каждый вызов: меняем флаг только при переходе.
        target_stale = 1 if (changed or deleted or added) else 0
        current = self.db.conn.execute(
            "SELECT stale FROM index_meta WHERE project_id = ?", (project_id,)
        ).fetchone()
        if current is None or bool(current["stale"]) != bool(target_stale):
            with self.db.transaction() as cur:
                cur.execute(
                    "UPDATE index_meta SET stale = ? WHERE project_id = ?",
                    (target_stale, project_id),
                )

        return {"changed": sorted(changed), "deleted": sorted(deleted), "added": sorted(added)}

    @staticmethod
    def _scan_added(
        root: Path,
        scan_roots: list[Any],
        suffixes: set[str],
        stored: dict[str, str],
        added: list[str],
    ) -> None:
        seen = set(added)
        for scan_root in scan_roots:
            candidate = Path(str(scan_root))
            absolute_root = candidate if candidate.is_absolute() else root / candidate
            if not absolute_root.is_dir():
                continue
            for absolute in _walk_sources(absolute_root, suffixes):
                try:
                    relative = str(absolute.relative_to(root)).replace("\\", "/")
                except ValueError:
                    relative = str(absolute)
                if relative not in stored and relative not in seen:
                    seen.add(relative)
                    added.append(relative)

    def _require_project(self, project_id: str) -> None:
        row = self.db.conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"проект не найден: {project_id}")


def _diagnostics_detail(
    diagnostics: list[dict[str, Any]],
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Сохраняет причины диагностики, а не только их число.

    В meta нельзя класть произвольные объекты: только JSON-совместимые поля.
    """
    result: list[dict[str, Any]] = []
    for item in diagnostics[:limit]:
        if not isinstance(item, dict):
            result.append({"message": str(item)})
            continue
        entry: dict[str, Any] = {}
        for key in ("level", "severity", "message", "file", "line", "column", "code"):
            value = item.get(key)
            if value is not None and isinstance(value, (str, int, float, bool)):
                entry[key] = value
        if not entry:
            entry["message"] = str(item)
        result.append(entry)
    return result


def _new_watched_files(
    root: Path,
    extra: dict[str, Any],
    stored: dict[str, str],
) -> list[str]:
    """Новые build-файлы в каталогах, которые влияют на индекс.

    Имена задаёт адаптер (например, pom.xml/build.gradle), поэтому ядро не
    зависит от Java. Сканируются только сохранённые каталоги модулей.
    """
    directories = extra.get("watch_dirs") or []
    names = extra.get("watch_names") or []
    if not isinstance(directories, list) or not isinstance(names, list):
        return []
    result: list[str] = []
    for raw_directory in directories:
        directory = Path(str(raw_directory))
        absolute_directory = directory if directory.is_absolute() else root / directory
        if not absolute_directory.is_dir():
            continue
        for raw_name in names:
            name = str(raw_name)
            if not name or Path(name).name != name:
                continue
            candidate = absolute_directory / name
            if not candidate.is_file():
                continue
            try:
                relative = str(candidate.relative_to(root)).replace("\\", "/")
            except ValueError:
                continue
            if relative not in stored and relative not in result:
                result.append(relative)
    return result


def _walk_sources(root: Path, suffixes: set[str]):
    # Каталоги зависимостей и артефактов: внутри них нет исходников проекта.
    skip = {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "target",
        "build",
        "out",
        "dist",
        "__pycache__",
        ".tox",
        ".nox",
        ".mypy_cache",
        ".pytest_cache",
        ".eggs",
        "site-packages",
        "htmlcov",
    }
    # os.walk с pruning: rglob сначала обходил .git/node_modules/target,
    # а фильтрация происходила уже после обхода. На больших проектах это
    # доминировало по времени.
    for current, directories, names in os.walk(root):
        directories[:] = sorted(
            name
            for name in directories
            if name not in skip and not name.startswith("cmake-build-")
        )
        for name in sorted(names):
            path = Path(current) / name
            if path.suffix in suffixes:
                yield path


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_load(value: str | None) -> dict[str, Any]:
    import json

    if not value:
        return {}
    return json.loads(value)
