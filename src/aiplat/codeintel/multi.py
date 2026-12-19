"""Мультиязычный адаптер: один проект — несколько языковых графов.

Ядро хранит символы и вызовы без языковых таблиц, поэтому достаточно слить
payload'ы Java/Python/TypeScript в один. Частичная индексация делегируется
языковым адаптерам: каждый обновляет свои изменённые файлы.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .cpp import SUFFIXES as CPP_SUFFIXES
from .java import AdapterUnavailable
from .models import IndexPayload
from .registry import build_adapter, detect_languages


class MultiAdapter:
    language = "polyglot"
    name = "multi"
    supports_incremental = True

    def check(self) -> dict[str, Any]:
        checks = {}
        for language in ("cpp", "java", "kotlin", "python", "typescript"):
            try:
                checks[language] = build_adapter(language).check()
            except AdapterUnavailable as error:
                checks[language] = {"ok": False, "error": str(error)}
        return {
            "ok": any(item.get("ok") for item in checks.values()),
            "adapters": checks,
        }

    def index(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        root_path = Path(root).expanduser().resolve()
        languages = detect_languages(root_path)
        if not languages:
            raise AdapterUnavailable("в проекте не найдено исходников")

        payloads: list[IndexPayload] = []
        diagnostics: list[dict[str, Any]] = []
        for language in languages:
            try:
                payload = build_adapter(language).index(
                    root_path,
                    source_roots=source_roots,
                    classpath=classpath,
                )
            except AdapterUnavailable as error:
                diagnostics.append(
                    {
                        "level": "warning",
                        "message": f"{language}: {error}",
                    }
                )
                continue
            payloads.append(payload)
            diagnostics.extend(payload.diagnostics)

        if not payloads:
            raise AdapterUnavailable(
                "ни один языковой адаптер не смог проиндексировать проект"
            )
        return self._merge(root_path, languages, payloads, diagnostics)

    def index_files(
        self,
        root: str | Path,
        files: list[str | Path],
        *,
        context: Any = (),
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        """Инкрементальный проход: каждый язык обновляет свои файлы."""
        root_path = Path(root).expanduser().resolve()
        groups: dict[str, list[str]] = {
            "cpp": [],
            "python": [],
            "java": [],
            "kotlin": [],
            "typescript": [],
        }
        for item in files:
            suffix = Path(str(item)).suffix
            if suffix in CPP_SUFFIXES:
                groups["cpp"].append(str(item))
            elif suffix == ".py":
                groups["python"].append(str(item))
            elif suffix == ".java":
                groups["java"].append(str(item))
            elif suffix in (".kt", ".kts"):
                groups["kotlin"].append(str(item))
            elif suffix in (".ts", ".tsx", ".js", ".jsx"):
                groups["typescript"].append(str(item))

        payloads: list[IndexPayload] = []
        for language, group in groups.items():
            if not group:
                continue
            adapter = build_adapter(language)
            if not getattr(adapter, "supports_incremental", False):
                raise AdapterUnavailable(
                    f"{language} не поддерживает частичную индексацию"
                )
            payloads.append(
                adapter.index_files(
                    root_path,
                    group,
                    context=context,
                    source_roots=source_roots,
                    classpath=classpath,
                )
            )
        if not payloads:
            raise AdapterUnavailable("нет файлов поддерживаемых языков")
        return self._merge(root_path, list(groups), payloads, [])

    def _merge(
        self,
        root_path: Path,
        languages: list[str],
        payloads: list[IndexPayload],
        diagnostics: list[dict[str, Any]],
    ) -> IndexPayload:
        files: list[dict[str, Any]] = []
        symbols = []
        calls = []
        relations = []
        roots: set[str] = set()
        suffixes: set[str] = set()
        classpath: set[str] = set()
        watch_dirs: set[str] = set()
        watch_names: set[str] = set()
        scopes: list[dict[str, Any]] = []
        for payload in payloads:
            for item in payload.files:
                files.append({**item, "language": payload.language})
            symbols.extend(payload.symbols)
            calls.extend(payload.calls)
            relations.extend(payload.relations)
            roots.update(
                item if item else "."
                for item in (payload.source_roots or [])
            )
            suffixes.update(payload.source_suffixes or [])
            classpath.update(payload.classpath or [])
            watch_dirs.update(payload.watch_dirs or [])
            watch_names.update(payload.watch_names or [])
            diagnostics.extend(payload.diagnostics)
            scopes.append(
                {
                    "language": payload.language,
                    "roots": [item if item else "." for item in payload.source_roots],
                    "suffixes": list(payload.source_suffixes or []),
                }
            )

        return IndexPayload(
            language="polyglot",
            adapter="multi",
            root=str(root_path),
            files=files,
            symbols=symbols,
            calls=calls,
            relations=relations,
            diagnostics=diagnostics,
            note="polyglot: " + ", ".join(languages),
            source_roots=sorted(roots) or ["."],
            classpath=sorted(classpath),
            source_suffixes=sorted(suffixes),
            watch_dirs=sorted(watch_dirs),
            watch_names=sorted(watch_names),
            scopes=scopes,
        )
