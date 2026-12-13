"""Общая (языконезависимая) модель графа кода.

Ни одно поле здесь не знает про Java. Языковая специфика живёт в адаптере
и сохраняется в `language`, `kind`, `modifiers` и `signature`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CodeSymbol:
    id: str
    language: str
    kind: str
    name: str
    qualified_name: str
    owner_id: str | None
    signature: str | None
    file_path: str
    start_line: int
    end_line: int
    module: str | None = None
    modifiers: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "language": self.language,
            "kind": self.kind,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "signature": self.signature,
            "file": self.file_path,
            "lines": [self.start_line, self.end_line],
            "module": self.module,
            "modifiers": self.modifiers,
        }


@dataclass(frozen=True)
class CallEdge:
    caller_id: str
    callee_id: str | None
    callee_hint: str | None
    resolution: str
    dispatch: str | None
    file_path: str
    line: int
    column: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "caller": self.caller_id,
            "callee": self.callee_id,
            "callee_hint": self.callee_hint,
            "resolution": self.resolution,
            "dispatch": self.dispatch,
            "file": self.file_path,
            "line": self.line,
        }


@dataclass(frozen=True)
class CodeRelation:
    from_id: str
    to_id: str
    kind: str
    file_path: str | None = None
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.from_id,
            "to": self.to_id,
            "kind": self.kind,
            "file": self.file_path,
            "line": self.line,
        }


@dataclass(frozen=True)
class IndexMeta:
    project_id: str
    language: str
    adapter: str
    root: str
    indexed_at: str
    files: int
    symbols: int
    calls: int
    unresolved_calls: int
    stale: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "language": self.language,
            "adapter": self.adapter,
            "root": self.root,
            "indexed_at": self.indexed_at,
            "files": self.files,
            "symbols": self.symbols,
            "calls": self.calls,
            "unresolved_calls": self.unresolved_calls,
            "external_calls": self.extra.get("external_calls", 0),
            "stale": self.stale,
            "mode": self.extra.get("mode", "code"),
            "applicable": self.extra.get(
                "applicable", self.extra.get("mode", "code") != "docs"
            ),
            "source_roots": self.extra.get("source_roots", []),
            "classpath": self.extra.get("classpath", []),
            "diagnostics": self.extra.get("diagnostics", 0),
            "diagnostics_detail": self.extra.get("diagnostics_detail", []),
        }


@dataclass(frozen=True)
class IndexPayload:
    """Нормализованный результат работы любого языкового адаптера."""

    language: str
    adapter: str
    root: str
    files: list[dict[str, Any]]
    symbols: list[CodeSymbol]
    calls: list[CallEdge]
    relations: list[CodeRelation]
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    note: str | None = None
    source_roots: list[str] = field(default_factory=list)
    classpath: list[str] = field(default_factory=list)
    source_suffixes: list[str] = field(default_factory=list)
    watch_dirs: list[str] = field(default_factory=list)
    watch_names: list[str] = field(default_factory=list)
    # Фактические области каждого языкового адаптера: у polyglot они могут
    # различаться (Python сужается до src-layout, TypeScript сканирует корень).
    # Проверка свежести обязана идти по ним, а не по объединению корней.
    scopes: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "code"  # code | docs

    @classmethod
    def from_adapter_json(cls, payload: dict[str, Any]) -> "IndexPayload":
        if payload.get("schema_version") != 1:
            raise ValueError("неподдерживаемая версия схемы адаптера")

        language = str(payload.get("language") or "")
        if not language:
            raise ValueError("адаптер не указал язык")

        symbols = [
            CodeSymbol(
                id=str(item["id"]),
                language=str(item.get("language") or language),
                kind=str(item.get("kind") or "symbol"),
                name=str(item.get("name") or ""),
                qualified_name=str(item.get("qualified_name") or item["id"]),
                owner_id=item.get("owner_id"),
                signature=item.get("signature"),
                file_path=str(item["file_path"]),
                start_line=int(item.get("start_line") or 0),
                end_line=int(item.get("end_line") or 0),
                module=item.get("module"),
                modifiers=item.get("modifiers"),
            )
            for item in payload.get("symbols") or []
        ]

        calls = [
            CallEdge(
                caller_id=str(item["caller_id"]),
                callee_id=item.get("callee_id"),
                callee_hint=item.get("callee_hint"),
                resolution=str(item.get("resolution") or "unresolved"),
                dispatch=item.get("dispatch"),
                file_path=str(item.get("file_path") or ""),
                line=int(item.get("line") or 0),
                column=item.get("column"),
            )
            for item in payload.get("calls") or []
        ]

        relations = [
            CodeRelation(
                from_id=str(item["from_id"]),
                to_id=str(item["to_id"]),
                kind=str(item.get("kind") or "relation"),
                file_path=item.get("file_path"),
                line=item.get("line"),
            )
            for item in payload.get("relations") or []
        ]

        return cls(
            language=language,
            adapter=str(payload.get("adapter") or language),
            root=str(payload.get("root") or ""),
            files=list(payload.get("files") or []),
            symbols=symbols,
            calls=calls,
            relations=relations,
            diagnostics=list(payload.get("diagnostics") or []),
            note=payload.get("note"),
            source_roots=[str(item) for item in payload.get("source_roots") or []],
            classpath=[str(item) for item in payload.get("classpath") or []],
            source_suffixes=[str(item) for item in payload.get("source_suffixes") or []],
            watch_dirs=[str(item) for item in payload.get("watch_dirs") or []],
            watch_names=[str(item) for item in payload.get("watch_names") or []],
            scopes=[
                dict(item)
                for item in payload.get("scopes") or []
                if isinstance(item, dict)
            ],
        )
