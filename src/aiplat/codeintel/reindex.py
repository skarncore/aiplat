"""Оркестрация переиндексации: no-op, частичное обновление, полный fallback.

Полная замена остаётся эталоном. Частичное обновление разрешено только когда
набор символов в изменённых файлах не изменился, а их вид, владелец,
модификаторы, сигнатуры и (для Java) иерархия классов стабильны: тогда рёбра
из неизменённых файлов остаются корректными. Любое структурное изменение
откатывается к полной индексации.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from ..storage import Database
from .models import CodeRelation, CodeSymbol, IndexMeta, IndexPayload
from .registry import (
    build_adapter,
    count_sources,
    detect_language,
    source_count_for,
)
from .store import CodeIndexRepository


def _resolve_auto_language(
    previous: IndexMeta | None,
    root: Path,
    counts: dict[str, int],
) -> str:
    """Выбирает язык, не залипая на первом решении.

    Язык меняется, только если старый индекс пуст или новый набор заметно
    доминирует: это защищает от случайного переключения из-за пары файлов.
    """
    detected = detect_language(root)
    if previous is None:
        return detected
    if previous.language == detected:
        return detected
    if previous.files == 0:
        return detected
    # Polyglot — надмножество: второй язык с >= 5 файлов уже повод переключиться.
    if detected == "polyglot" and previous.language != "polyglot":
        return detected
    if previous.language == "polyglot" and detected != "polyglot":
        return detected

    detected_count = source_count_for(counts, detected)
    previous_count = source_count_for(counts, previous.language)
    if detected_count >= 5 and detected_count >= 2 * max(1, previous_count):
        return detected
    return previous.language


def _docs_payload(root: Path) -> IndexPayload:
    """Пустой индекс для проекта без исходников: это не ошибка, а режим."""
    return IndexPayload(
        language="none",
        adapter="none",
        root=str(root),
        files=[],
        symbols=[],
        calls=[],
        relations=[],
        note="docs-only: исходников поддерживаемых языков нет",
        mode="docs",
    )


def reindex_project(
    db: Database,
    project_id: str,
    root: str | Path,
    *,
    language: str = "auto",
    classpath: list[str] | None = None,
    source_roots: list[str] | None = None,
    incremental: bool = True,
) -> dict[str, Any]:
    """Переиндексировать проект с безопасным частичным обновлением.

    ``source_roots`` и ``classpath`` считаются сменой конфигурации: при их
    явной передаче выполняется полная индексация. ``incremental=False`` тоже
    принудительно включает полный путь.
    """
    root_path = Path(root).expanduser().resolve()
    index_repo = CodeIndexRepository(db)
    previous = index_repo.meta(project_id)
    requested = (language or "auto").strip() or "auto"

    counts = count_sources(root_path) if requested == "auto" else None
    if (
        requested == "auto"
        and counts is not None
        and counts["py"] + counts["java"] + counts["ts"] + counts["kt"] + counts["cpp"] == 0
        and not source_roots
        and not classpath
    ):
        meta = index_repo.replace(
            project_id,
            _docs_payload(root_path),
            requested_source_roots=list(source_roots or []),
        )
        return _response(
            meta,
            mode="docs",
            reused=False,
            changes={"changed": [], "deleted": [], "added": []},
            diagnostics=[],
            files_reindexed=0,
        )

    if requested == "auto":
        assert counts is not None
        resolved = _resolve_auto_language(previous, root_path, counts)
    else:
        resolved = requested

    changes: dict[str, list[str]] = {"changed": [], "deleted": [], "added": []}
    fallback_reason: str | None = None

    # Удалённый jar — повод не «оптимизировать» noop-проходом, а пересобрать
    # classpath: иначе сохранённый набор останется в meta навсегда.
    previous_classpath = (
        previous.extra.get("classpath") or [] if previous is not None else []
    )
    classpath_missing = bool(previous_classpath) and not _classpath_entries_exist(
        previous_classpath, previous.root
    )

    if (
        incremental
        and previous is not None
        and previous.language == resolved
        and classpath is None
        and not source_roots
        and not classpath_missing
    ):
        changes = index_repo.changed_files(project_id)
        if not any(changes.values()):
            current = index_repo.meta(project_id)
            assert current is not None
            return _response(
                current,
                mode="noop",
                reused=True,
                changes=changes,
                diagnostics=[],
                files_reindexed=0,
            )

        adapter = build_adapter(resolved)
        if not getattr(adapter, "supports_incremental", False):
            fallback_reason = "адаптер не поддерживает частичную индексацию"
        elif changes["added"] or changes["deleted"]:
            fallback_reason = "добавлены или удалены файлы"
        elif not changes["changed"]:
            fallback_reason = "нет изменённых файлов для частичного обновления"
        else:
            old_symbols = index_repo.symbols(project_id)
            old_relations = index_repo.relations(
                project_id, files=changes["changed"]
            )
            try:
                payload = adapter.index_files(
                    root_path,
                    changes["changed"],
                    context=old_symbols,
                    source_roots=_incremental_roots(previous),
                    classpath=previous.extra.get("classpath") or None,
                )
            except Exception as error:  # noqa: BLE001 — частичный путь не должен мешать полному
                fallback_reason = (
                    "частичная индексация не удалась: "
                    f"{type(error).__name__}: {error}"
                )
            else:
                blocker = _incremental_blocker(
                    old_symbols,
                    old_relations,
                    payload,
                    changes["changed"],
                    resolved,
                )
                if blocker is None:
                    meta = index_repo.replace_files(
                        project_id, payload, changes["changed"]
                    )
                    return _response(
                        meta,
                        mode="incremental",
                        reused=False,
                        changes=changes,
                        diagnostics=payload.diagnostics,
                        files_reindexed=len(changes["changed"]),
                    )
                fallback_reason = blocker

    # Полная индексация: единственный путь при структурных изменениях и для
    # адаптеров, которые не умеют анализировать отдельные файлы. Если явные
    # корни не переданы, повторяем только пользовательский выбор: объединение
    # автообластей (например, [".", "src"]) нельзя передавать обратно, иначе
    # Python расширится с src до всего проекта.
    effective_roots = source_roots
    if effective_roots is None and previous is not None and previous.language == resolved:
        requested = previous.extra.get("requested_source_roots")
        if requested is not None:
            effective_roots = requested or None
        elif previous.language != "polyglot":
            # Старый одиночный индекс: объединение корней совпадает с областью
            # адаптера, поэтому явный выбор можно безопасно повторить.
            effective_roots = previous.extra.get("source_roots") or None

    # Явный classpath — тоже часть конфигурации: он сохраняется в состоянии и
    # переиспользуется полной индексацией, пока не изменились build-файлы.
    # Иначе инкремент с fallback или авто-reindex теряли внешние jar и Java
    # снова оставалась без Spring/Jackson.
    effective_classpath = classpath
    stored_classpath = (
        previous.extra.get("classpath") or [] if previous is not None else []
    )
    reused_stored = False
    if effective_classpath is None and stored_classpath:
        # Сначала дешёвая проверка: удалённый jar нельзя передавать в javac.
        if _classpath_entries_exist(stored_classpath, previous.root) and (
            _classpath_still_valid(index_repo, project_id, previous)
        ):
            effective_classpath = stored_classpath
            reused_stored = True

    adapter = build_adapter(resolved)
    payload = adapter.index(
        root_path,
        source_roots=effective_roots,
        classpath=effective_classpath,
    )
    if effective_classpath is not None:
        payload = replace(
            payload, classpath=[str(item) for item in effective_classpath]
        )
    # Явный пустой список очищает сохранённый набор. Если сохранённый набор
    # отвергнут (build-файлы или jar), не даём store вернуть его обратно через
    # fallback на previous_extra.
    if classpath is not None:
        classpath_override = [str(item) for item in effective_classpath or []]
    elif stored_classpath and not reused_stored:
        classpath_override = [str(item) for item in payload.classpath or []]
    else:
        classpath_override = None
    meta = index_repo.replace(
        project_id,
        payload,
        requested_source_roots=list(source_roots or []),
        classpath_override=classpath_override,
    )
    return _response(
        meta,
        mode="full",
        reused=False,
        changes=changes,
        diagnostics=payload.diagnostics,
        files_reindexed=meta.files,
        fallback_reason=fallback_reason,
    )


def _classpath_entries_exist(
    classpath: list[Any],
    project_root: str,
) -> bool:
    """Все пути classpath ещё существуют.

    Удалённый или переехавший jar нельзя передавать дальше: javac начнёт
    выдавать диагностику, а resolution тихо просядет. Относительные пути
    считаются от корня проекта, как их трактует Java-адаптер.
    """
    root = Path(project_root)
    for item in classpath:
        path = Path(str(item))
        if not path.is_absolute():
            path = root / path
        if not path.exists():
            return False
    return True


def _classpath_still_valid(
    index_repo: CodeIndexRepository,
    project_id: str,
    previous: IndexMeta,
) -> bool:
    """Сохранённый classpath актуален, пока build-файлы не менялись.

    Версии зависимостей живут в pom.xml/build.gradle, поэтому после их
    изменения сохранённый набор jar нужно собрать заново.
    """
    watch = set(previous.extra.get("watch_names") or [])
    if not watch:
        return True
    try:
        changes = index_repo.changed_files(project_id, include_new=False)
    except Exception:  # noqa: BLE001 — проверка не должна мешать индексации
        return True
    touched = [*changes.get("changed", []), *changes.get("deleted", [])]
    return not any(Path(path).name in watch for path in touched)


def _incremental_roots(previous: IndexMeta | None) -> list[str] | None:
    """Корни для частичного прохода без искажения автообластей.

    Новые индексы хранят пользовательский выбор отдельно от слияния
    автообластей. Для старых polyglot-индексов безопаснее автообнаружение:
    переданное объединение ``[".", "src"]`` расширило бы Python до корня.
    """
    if previous is None:
        return None
    if "requested_source_roots" in previous.extra:
        return previous.extra.get("requested_source_roots") or None

    scopes = previous.extra.get("scopes")
    if isinstance(scopes, list) and scopes:
        roots = [
            tuple(scope.get("roots") or ())
            for scope in scopes
            if isinstance(scope, dict)
        ]
        if roots and all(item == roots[0] for item in roots):
            return list(roots[0]) or None
        return None

    if previous.language == "polyglot":
        return None
    return previous.extra.get("source_roots") or None


def _response(
    meta: IndexMeta,
    *,
    mode: str,
    reused: bool,
    changes: dict[str, list[str]],
    diagnostics: Iterable[dict[str, Any]],
    files_reindexed: int,
    fallback_reason: str | None = None,
) -> dict[str, Any]:
    index_mode = meta.extra.get("mode", "code")
    payload = {
        "project_id": meta.project_id,
        "language": meta.language,
        "adapter": meta.adapter,
        **meta.to_dict(),
        "mode": mode,
        "index_mode": index_mode,
        "applicable": index_mode != "docs",
        "coverage": _coverage(meta, changes, mode),
        "reused": reused,
        "files_reindexed": files_reindexed,
        "changes": changes,
        "diagnostics": list(diagnostics)[:10],
    }
    if fallback_reason:
        payload["fallback_reason"] = fallback_reason
    return payload


def _coverage(
    meta: IndexMeta,
    changes: dict[str, list[str]],
    mode: str,
) -> float | None:
    """Доля известных файлов, попавших в индекс.

    Полная и docs-индексация не имеют «новых» файлов по определению. Для
    остальных режимов новые файлы на диске уменьшают покрытие.
    """
    if meta.extra.get("mode", "code") == "docs":
        return None
    if meta.files == 0:
        return 0.0
    if mode == "full":
        return 1.0
    added = len(changes.get("added", []))
    return round(meta.files / max(1, meta.files + added), 3)


def _incremental_blocker(
    old_symbols: list[CodeSymbol],
    old_relations: list[CodeRelation],
    payload: IndexPayload,
    changed: list[str],
    language: str,
) -> str | None:
    changed_set = set(changed)
    if payload.language != language:
        return "адаптер вернул другой язык"
    if not payload.files:
        return "адаптер не вернул изменённые файлы"

    payload_files = {str(item.get("path") or "") for item in payload.files}
    if payload_files != changed_set or len(payload.files) != len(changed_set):
        return "адаптер вернул неполный набор изменённых файлов"

    old_by_file: dict[str, dict[str, CodeSymbol]] = {}
    for symbol in old_symbols:
        old_by_file.setdefault(symbol.file_path, {})[symbol.id] = symbol

    new_by_file: dict[str, dict[str, CodeSymbol]] = {}
    seen_new: set[str] = set()
    for symbol in payload.symbols:
        if symbol.file_path not in changed_set:
            return f"символ вне изменённых файлов: {symbol.id}"
        if symbol.id in seen_new:
            return f"дубликат символа в частичном payload: {symbol.id}"
        seen_new.add(symbol.id)
        new_by_file.setdefault(symbol.file_path, {})[symbol.id] = symbol

    for path in changed_set:
        old = old_by_file.get(path, {})
        new = new_by_file.get(path, {})
        if set(old) != set(new):
            return f"изменился набор символов: {path}"
        for symbol_id, before in old.items():
            after = new[symbol_id]
            if (
                before.kind,
                before.owner_id,
                before.name,
                before.qualified_name,
                before.module,
                before.modifiers,
                before.signature,
            ) != (
                after.kind,
                after.owner_id,
                after.name,
                after.qualified_name,
                after.module,
                after.modifiers,
                after.signature,
            ):
                return f"изменился вид, владелец, модификаторы или сигнатура символа: {symbol_id}"

    if _hierarchy(old_relations) != _hierarchy(payload.relations):
        return "изменилась иерархия классов"

    old_by_id = {symbol.id: symbol for symbol in old_symbols}
    for symbol in payload.symbols:
        previous = old_by_id.get(symbol.id)
        if previous is not None and previous.file_path not in changed_set:
            return f"символ уже принадлежит другому файлу: {symbol.id}"

    for call in payload.calls:
        if call.file_path not in changed_set:
            return f"вызов вне изменённых файлов: {call.caller_id}"
    for relation in payload.relations:
        if not relation.file_path or relation.file_path not in changed_set:
            return "связь вне изменённых файлов"

    return None


def _hierarchy(relations: Iterable[CodeRelation]) -> set[tuple[str, str, str]]:
    return {
        (relation.from_id, relation.to_id, relation.kind)
        for relation in relations
        if relation.kind in ("extends", "implements")
    }
