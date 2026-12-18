"""Запросы к графу кода.

Ответы компактные и ограниченные по размеру: агент сначала находит
релевантный участок, потом раскрывает связи. Весь граф в контекст не уходит.
"""

from __future__ import annotations

import re
from collections import deque
from pathlib import PurePosixPath
from typing import Any

from ..storage import Database
from .store import CodeIndexRepository

MAX_LIMIT = 200
_SCOPES = ("prod", "test", "docs")


def _clip(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


def _check_scope(scope: str | None) -> str | None:
    if scope in (None, "", "all"):
        return None
    if scope not in _SCOPES:
        raise ValueError("scope должен быть all, prod, test или docs")
    return scope


def _scope_sql(column: str) -> str:
    """Классификация файла по пути: prod, test или docs.

    Шаблоны проверяют границы сегментов пути, а подчёркивания в ``LIKE``
    экранированы: иначе ``protest_handler.py`` или ``inspect/a.py``
    ошибочно попадали бы в тесты.
    """
    return (
        "CASE "
        f"WHEN {column} LIKE 'docs/%' OR {column} LIKE '%/docs/%' "
        f"OR {column} LIKE 'doc/%' OR {column} LIKE '%/doc/%' THEN 'docs' "
        f"WHEN {column} LIKE 'tests/%' OR {column} LIKE '%/tests/%' "
        f"OR {column} LIKE 'test/%' OR {column} LIKE '%/test/%' "
        f"OR {column} LIKE '\\_\\_tests\\_\\_/%' ESCAPE '\\' "
        f"OR {column} LIKE '%/\\_\\_tests\\_\\_/%' ESCAPE '\\' "
        f"OR {column} LIKE 'test\\_%' ESCAPE '\\' "
        f"OR {column} LIKE '%/test\\_%' ESCAPE '\\' "
        f"OR {column} LIKE '%\\_test.%' ESCAPE '\\' "
        f"OR {column} LIKE '%.test.%' OR {column} LIKE '%.spec.%' "
        f"OR {column} LIKE 'spec/%' OR {column} LIKE '%/spec/%' THEN 'test' "
        "ELSE 'prod' END"
    )


def _row_symbol(row: Any) -> dict[str, Any]:
    return {
        "id": row["symbol_id"],
        "language": row["language"],
        "kind": row["kind"],
        "name": row["name"],
        "qualified_name": row["qualified_name"],
        "signature": row["signature"],
        "file": row["file_path"],
        "lines": [row["start_line"], row["end_line"]],
        "module": row["module"],
    }


class CodeIntel:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.index = CodeIndexRepository(db)

    # ── поиск и чтение ──────────────────────────────────────────────────
    def find_symbol(
        self,
        project_id: str,
        name: str,
        *,
        kind: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        limit = _clip(limit)
        clauses = ["project_id = ?", "(name = ? OR qualified_name = ? OR qualified_name LIKE ?)"]
        params: list[Any] = [project_id, name, name, f"%{name}%"]
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        params.append(limit)

        rows = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE " + " AND ".join(clauses)
            + " ORDER BY CASE WHEN name = ? THEN 0 ELSE 1 END, length(qualified_name) LIMIT ?",
            [*params[:-1], name, params[-1]],
        ).fetchall()
        if rows:
            return [_row_symbol(row) for row in rows]

        return self._find_symbol_tokens(project_id, name, kind=kind, limit=limit)

    def _find_symbol_tokens(
        self,
        project_id: str,
        query: str,
        *,
        kind: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Fallback: «track card» и «track_card» находят ``TrackCard``."""
        tokens = _search_tokens(query)
        if not tokens:
            return []
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        for token in tokens:
            pattern = f"%{token}%"
            clauses.append(
                "(name LIKE ? OR qualified_name LIKE ? OR COALESCE(signature, '') LIKE ?)"
            )
            params.extend([pattern, pattern, pattern])
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        params.append(limit)
        rows = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE " + " AND ".join(clauses)
            + " ORDER BY length(qualified_name) LIMIT ?",
            params,
        ).fetchall()
        return [_row_symbol(row) for row in rows]

    def resolve_reference(
        self, project_id: str, reference: str, *, candidate_limit: int = 5
    ) -> dict[str, Any]:
        """Найти символ по id, имени, ``file:line`` или пути к файлу.

        Неоднозначность не разрешается угадыванием: возвращаются кандидаты,
        чтобы агент выбрал сам. Путь к файлу даёт кандидатов-символов этого
        файла; совпадение с именем файла (TitlePage.tsx → TitlePage) идёт первым.
        """
        ref = (reference or "").strip()
        if not ref:
            return {"match": "empty", "candidates": []}
        position = _parse_position(ref)
        if position is not None:
            file_path, line = position
            symbol = self.definition(project_id, file_path, line)
            if symbol is not None:
                return {"match": "position", "symbol": symbol}
            return {"match": "not_found", "candidates": []}

        if "/" in ref or "\\" in ref or "." in ref:
            rows = self.file_symbols(project_id, ref, limit=MAX_LIMIT)
            if rows:
                stem = PurePosixPath(ref.replace("\\", "/")).stem.lower()

                def rank(item: dict[str, Any]) -> int:
                    exact = item["name"].lower() == stem
                    if exact and item["kind"] not in ("module", "field"):
                        return 0
                    if exact:
                        return 1
                    return 2 if item["kind"] != "field" else 3

                ordered = sorted(
                    rows, key=lambda item: (rank(item), item["lines"][0])
                )
                return {
                    "match": "file",
                    "file": ref,
                    "candidates": ordered[: max(candidate_limit, 1)],
                    "total": len(ordered),
                }

        symbol = self.get_symbol(project_id, ref)
        if symbol is not None:
            return {"match": "id", "symbol": symbol}

        found = self.find_symbol(project_id, ref, limit=MAX_LIMIT)
        qualified = [item for item in found if item["qualified_name"] == ref]
        if qualified:
            return {"match": "qualified", "symbol": qualified[0]}
        exact = [item for item in found if item["name"] == ref]
        if len(exact) == 1:
            return {"match": "name", "symbol": exact[0]}
        if len(exact) > 1:
            return {"match": "ambiguous", "candidates": exact[:candidate_limit]}
        if len(found) == 1:
            return {"match": "partial", "symbol": found[0]}
        if found:
            return {"match": "ambiguous", "candidates": found[:candidate_limit]}
        return {"match": "not_found", "candidates": []}


    def get_symbol(self, project_id: str, symbol_id: str) -> dict[str, Any] | None:
        row = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE project_id = ? AND symbol_id = ?",
            (project_id, symbol_id),
        ).fetchone()
        return None if row is None else _row_symbol(row)

    def definition(self, project_id: str, file_path: str, line: int) -> dict[str, Any] | None:
        """Самое внутреннее определение, накрывающее позицию."""
        row = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE project_id = ? AND file_path = ? "
            "AND start_line <= ? AND end_line >= ? "
            "ORDER BY (end_line - start_line) ASC LIMIT 1",
            (project_id, file_path, line, line),
        ).fetchone()
        return None if row is None else _row_symbol(row)

    def file_symbols(self, project_id: str, file_path: str, *, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.conn.execute(
            "SELECT * FROM code_symbols WHERE project_id = ? AND file_path = ? "
            "ORDER BY start_line LIMIT ?",
            (project_id, file_path, _clip(limit)),
        ).fetchall()
        return [_row_symbol(row) for row in rows]

    # ── вызовы ──────────────────────────────────────────────────────────
    def callers(
        self,
        project_id: str,
        symbol_id: str,
        *,
        limit: int = 50,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        scope = _check_scope(scope)
        scope_clause = ""
        params: list[Any] = [project_id, symbol_id]
        if scope:
            scope_clause = f" AND ({_scope_sql('c.file_path')}) = ?"
            params.append(scope)
        params.append(_clip(limit))
        rows = self.db.conn.execute(
            """
            SELECT c.caller_id, c.callee_id, c.resolution, c.dispatch, c.file_path, c.line,
                   s.qualified_name, s.kind, s.signature, s.start_line
            FROM code_calls c
            LEFT JOIN code_symbols s
                   ON s.project_id = c.project_id AND s.symbol_id = c.caller_id
            WHERE c.project_id = ? AND c.callee_id = ?
            """
            + scope_clause
            + """
            ORDER BY c.file_path, c.line
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [_row_caller(row) for row in rows]

    def callees(
        self,
        project_id: str,
        symbol_id: str,
        *,
        limit: int = 50,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        scope = _check_scope(scope)
        scope_clause = ""
        params: list[Any] = [project_id, symbol_id]
        if scope:
            scope_clause = f" AND ({_scope_sql('c.file_path')}) = ?"
            params.append(scope)
        params.append(_clip(limit))
        rows = self.db.conn.execute(
            """
            SELECT c.caller_id, c.callee_id, c.callee_hint, c.resolution, c.dispatch,
                   c.file_path, c.line,
                   s.qualified_name, s.kind, s.signature, s.start_line
            FROM code_calls c
            LEFT JOIN code_symbols s
                   ON s.project_id = c.project_id AND s.symbol_id = c.callee_id
            WHERE c.project_id = ? AND c.caller_id = ?
            """
            + scope_clause
            + """
            ORDER BY c.line
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [_row_callee(row) for row in rows]

    def outgoing_summary(
        self, project_id: str, symbol_id: str, *, scope: str | None = None
    ) -> dict[str, int]:
        """Сколько исходящих вызовов символа разрешено, не разрешено и внешнее."""
        scope = _check_scope(scope)
        scope_clause = ""
        params: list[Any] = [project_id, symbol_id]
        if scope:
            scope_clause = f" AND ({_scope_sql('file_path')}) = ?"
            params.append(scope)
        rows = self.db.conn.execute(
            "SELECT resolution, COUNT(*) AS count FROM code_calls "
            "WHERE project_id = ? AND caller_id = ?" + scope_clause + " GROUP BY resolution",
            params,
        ).fetchall()
        summary = {"exact": 0, "unresolved": 0, "external": 0}
        for row in rows:
            summary[row["resolution"]] = int(row["count"])
        return summary

    def scope_counts(
        self, project_id: str, symbol_id: str, direction: str = "in"
    ) -> dict[str, int]:
        """Счётчики вызовов по scope: prod, test, docs."""
        if direction not in {"in", "out"}:
            raise ValueError("direction должен быть 'in' или 'out'")
        column = "callee_id" if direction == "in" else "caller_id"
        rows = self.db.conn.execute(
            f"SELECT {_scope_sql('file_path')} AS scope, COUNT(*) AS count "
            f"FROM code_calls WHERE project_id = ? AND {column} = ? GROUP BY scope",
            (project_id, symbol_id),
        ).fetchall()
        counts = {"prod": 0, "test": 0, "docs": 0}
        for row in rows:
            counts[str(row["scope"])] = int(row["count"])
        return counts

    def incoming_count(
        self, project_id: str, symbol_id: str, *, scope: str | None = None
    ) -> int:
        scope = _check_scope(scope)
        scope_clause = ""
        params: list[Any] = [project_id, symbol_id]
        if scope:
            scope_clause = f" AND ({_scope_sql('file_path')}) = ?"
            params.append(scope)
        row = self.db.conn.execute(
            "SELECT COUNT(*) AS count FROM code_calls "
            "WHERE project_id = ? AND callee_id = ?" + scope_clause,
            params,
        ).fetchone()
        return int(row["count"])

    def outgoing_count(
        self, project_id: str, symbol_id: str, *, scope: str | None = None
    ) -> int:
        scope = _check_scope(scope)
        scope_clause = ""
        params: list[Any] = [project_id, symbol_id]
        if scope:
            scope_clause = f" AND ({_scope_sql('file_path')}) = ?"
            params.append(scope)
        row = self.db.conn.execute(
            "SELECT COUNT(*) AS count FROM code_calls "
            "WHERE project_id = ? AND caller_id = ?" + scope_clause,
            params,
        ).fetchone()
        return int(row["count"])

    def unresolved_references(
        self,
        project_id: str,
        symbol_id: str,
        *,
        sample_limit: int = 3,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Ссылки на имя символа, которые не удалось разрешить.

        Верхняя оценка: сравниваем последний сегмент подсказки с именем
        символа. Это не доказательство вызова, но защита от вывода
        «вызовов нет», когда на самом деле они есть, но не разрешены.
        ``scope`` сужает ``count`` и примеры, ``scopes`` остаётся полным.
        """
        scope = _check_scope(scope)
        symbol = self.get_symbol(project_id, symbol_id)
        if symbol is None or not symbol.get("name"):
            return {"count": 0, "samples": [], "scopes": {"prod": 0, "test": 0, "docs": 0}}
        name = symbol["name"]
        rows = self.db.conn.execute(
            "SELECT callee_hint, file_path, line, "
            + _scope_sql("file_path")
            + " AS scope FROM code_calls "
            "WHERE project_id = ? AND callee_id IS NULL AND callee_hint LIKE ?",
            (project_id, f"%{name}%"),
        ).fetchall()
        count = 0
        scopes = {"prod": 0, "test": 0, "docs": 0}
        samples: list[dict[str, Any]] = []
        for row in rows:
            hint = (row["callee_hint"] or "").strip()
            last = re.split(r"[.(]", hint)[-1].strip()
            if last != name:
                continue
            bucket = str(row["scope"])
            scopes[bucket] = scopes.get(bucket, 0) + 1
            if scope is not None and scope != bucket:
                continue
            count += 1
            if len(samples) < sample_limit:
                samples.append(
                    {"hint": hint[:120], "file": row["file_path"], "line": row["line"]}
                )
        return {"count": count, "samples": samples, "scopes": scopes}

    def trace(
        self,
        project_id: str,
        symbol_id: str,
        *,
        direction: str = "callees",
        depth: int = 3,
        limit: int = 100,
    ) -> dict[str, Any]:
        if direction not in {"callees", "callers"}:
            raise ValueError("direction должен быть 'callees' или 'callers'")
        depth = max(1, min(depth, 10))
        limit = _clip(limit)

        root = self.get_symbol(project_id, symbol_id)
        if root is None:
            raise KeyError(f"символ не найден: {symbol_id}")

        nodes: dict[str, dict[str, Any]] = {symbol_id: {**root, "depth": 0}}
        edges: list[dict[str, Any]] = []
        queue: deque[tuple[str, int]] = deque([(symbol_id, 0)])
        truncated = False

        while queue:
            current, level = queue.popleft()
            if level >= depth:
                continue
            related = (
                self.callees(project_id, current, limit=limit)
                if direction == "callees"
                else self.callers(project_id, current, limit=limit)
            )
            for edge in related:
                other = edge["callee"] if direction == "callees" else edge["caller"]
                edges.append({"from": current, "to": other, "depth": level + 1, **edge})
                if other is None or other in nodes:
                    continue
                if len(nodes) >= limit:
                    truncated = True
                    continue
                symbol = self.get_symbol(project_id, other)
                if symbol is None:
                    continue
                nodes[other] = {**symbol, "depth": level + 1}
                queue.append((other, level + 1))

        return {
            "root": symbol_id,
            "direction": direction,
            "depth": depth,
            "nodes": sorted(nodes.values(), key=lambda item: (item["depth"], item["id"])),
            "edges": edges,
            "truncated": truncated,
        }

    # ── зависимости ─────────────────────────────────────────────────────
    def relations(
        self,
        project_id: str,
        symbol_id: str,
        direction: str = "out",
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Символьные связи: renders, hook, extends, implements."""
        if direction not in {"out", "in"}:
            raise ValueError("direction должен быть 'out' или 'in'")
        column, other = (
            ("from_id", "to_id") if direction == "out" else ("to_id", "from_id")
        )
        rows = self.db.conn.execute(
            "SELECT r.kind, r.file_path, r.line, r.from_id, r.to_id, "
            "s.qualified_name AS other_qualified, s.name AS other_name, "
            "s.kind AS other_kind "
            "FROM code_relations r "
            f"LEFT JOIN code_symbols s ON s.project_id = r.project_id "
            f"AND s.symbol_id = r.{other} "
            f"WHERE r.project_id = ? AND r.{column} = ? "
            "AND r.kind IN ('renders', 'hook', 'extends', 'implements', 'route') "
            "ORDER BY r.kind, r.line LIMIT ?",
            (project_id, symbol_id, _clip(limit)),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            if row["kind"] == "route":
                target = str(row[other])
                result.append(
                    {
                        "kind": "route",
                        "id": target,
                        "route": target.removeprefix("route:"),
                        "file": row["file_path"],
                        "line": row["line"],
                    }
                )
                continue
            if row["other_name"] is None:
                continue
            result.append(
                {
                    "kind": row["kind"],
                    "id": row[other],
                    "name": row["other_name"],
                    "qualified_name": row["other_qualified"],
                    "file": row["file_path"],
                    "line": row["line"],
                }
            )
        return result

    def dependencies(
        self,
        project_id: str,
        *,
        file_path: str | None = None,
        module: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        limit = _clip(limit)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]

        if file_path:
            clauses.append("(from_id = ? OR to_id = ?)")
            params.extend([f"file:{file_path}", f"file:{file_path}"])
        elif module:
            clauses.append(
                "(from_id IN (SELECT 'file:' || path FROM code_files WHERE project_id = ? AND module = ?) "
                "OR to_id IN (SELECT 'file:' || path FROM code_files WHERE project_id = ? AND module = ?))"
            )
            params.extend([project_id, module, project_id, module])

        rows = self.db.conn.execute(
            "SELECT * FROM code_relations WHERE " + " AND ".join(clauses)
            + " ORDER BY file_path, line LIMIT ?",
            [*params, limit],
        ).fetchall()

        if file_path:
            scope_ids = {f"file:{file_path}"}
        elif module:
            module_rows = self.db.conn.execute(
                "SELECT path FROM code_files WHERE project_id = ? AND module = ?",
                (project_id, module),
            ).fetchall()
            scope_ids = {f"file:{row['path']}" for row in module_rows}
        else:
            scope_ids = set()

        outgoing = [row for row in rows if not scope_ids or row["from_id"] in scope_ids]
        incoming = [row for row in rows if not scope_ids or row["to_id"] in scope_ids]

        return {
            "scope": {"file": file_path, "module": module},
            "outgoing": [
                {"from": row["from_id"], "to": row["to_id"], "kind": row["kind"], "line": row["line"]}
                for row in outgoing
            ],
            "incoming": [
                {"from": row["from_id"], "to": row["to_id"], "kind": row["kind"], "line": row["line"]}
                for row in incoming
            ],
        }

    # ── состояние индекса ───────────────────────────────────────────────
    def status(self, project_id: str) -> dict[str, Any]:
        meta = self.index.meta(project_id)
        if meta is None:
            return {"project_id": project_id, "indexed": False}
        return {"indexed": True, **meta.to_dict()}

    def check_stale(self, project_id: str) -> dict[str, Any]:
        changes = self.index.changed_files(project_id)
        return {
            "project_id": project_id,
            "stale": any(changes.values()),
            **changes,
        }


def _search_tokens(value: str) -> list[str]:
    """Разбить запрос на токены: camelCase, snake_case, пробелы и пунктуация."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    result: list[str] = []
    for token in tokens:
        token = token.lower()
        if len(token) < 2 or token in result:
            continue
        result.append(token)
        if len(result) >= 6:
            break
    return result


def _parse_position(reference: str) -> tuple[str, int] | None:
    value = reference[5:] if reference.startswith("file:") else reference
    file_part, separator, line_part = value.rpartition(":")
    if not separator or not file_part or not line_part.isdigit():
        return None
    return file_part, int(line_part)


def _row_caller(row: Any) -> dict[str, Any]:
    return {
        "caller": row["caller_id"],
        "caller_qualified": row["qualified_name"],
        "caller_kind": row["kind"],
        "resolution": row["resolution"],
        "dispatch": row["dispatch"],
        "file": row["file_path"],
        "line": row["line"],
    }


def _row_callee(row: Any) -> dict[str, Any]:
    return {
        "caller": row["caller_id"],
        "callee": row["callee_id"],
        "callee_hint": row["callee_hint"],
        "callee_qualified": row["qualified_name"],
        "callee_kind": row["kind"],
        "resolution": row["resolution"],
        "dispatch": row["dispatch"],
        "file": row["file_path"],
        "line": row["line"],
    }
