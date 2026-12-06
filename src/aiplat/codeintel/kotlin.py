"""Kotlin-адаптер: граф кода без внешних зависимостей.

Парсер эвристический: маскирует комментарии/строки, находит объявления
(`class`, `interface`, `object`, `fun`, `val/var`, `typealias`) и вызовы по
тексту. Разрешаются только однозначные цели: точный id, член текущего
контейнера/пакета или уникальное имя. Всё остальное помечается `unresolved` —
без догадок.

Kotlin выбран первым из «остальных» языков: в Android-проектах это основной
язык, а `.kts` — build-скрипты. Адаптер не компилирует код и не запускает
Gradle.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .java import AdapterUnavailable
from .models import CallEdge, CodeRelation, CodeSymbol, IndexPayload
from .paths import FIXTURE_DIR, include_fixtures

SKIP_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    "build",
    "out",
    "target",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
}

SUFFIXES = (".kt", ".kts")

MODIFIERS = (
    "public|private|protected|internal|open|final|abstract|sealed|data|enum|"
    "annotation|value|inline|suspend|override|operator|infix|tailrec|external|"
    "const|lateinit|expect|actual|companion"
)

DECL_RE = re.compile(
    rf"^\s*((?:(?:{MODIFIERS})\s+)*)"
    r"(?:(class|interface|object)\s*([A-Za-z_]\w*)?"
    r"|fun\s+(?:<[^>\n]*>\s*)?(?:([A-Za-z_][\w.]*)\.)?([A-Za-z_]\w*)\s*\("
    r"|(val|var)\s+([A-Za-z_]\w*)"
    r"|typealias\s+([A-Za-z_]\w*))"
)
PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][\w.]*)", re.MULTILINE)
IMPORT_RE = re.compile(
    r"^\s*import\s+([A-Za-z_][\w.]*(?:\.\*)?)(?:\s+as\s+([A-Za-z_]\w*))?",
    re.MULTILINE,
)
CALL_RE = re.compile(
    r"(?<![\w.])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*(?:<[^<>\n]{0,60}>)?\s*\("
)

CALL_KEYWORDS = {
    "if",
    "for",
    "while",
    "when",
    "catch",
    "return",
    "throw",
    "else",
    "try",
    "do",
    "is",
    "as",
    "in",
    "out",
    "by",
    "super",
    "this",
    "class",
    "interface",
    "object",
    "fun",
    "val",
    "var",
    "typealias",
    "package",
    "import",
    "synchronized",
    "with",
    "apply",
    "run",
    "let",
    "also",
    "takeIf",
    "takeUnless",
    "require",
    "check",
    "println",
}


@dataclass
class _Decl:
    id: str
    kind: str
    name: str
    module: str
    group: str
    file_path: str
    owner: str | None
    start: int
    end: int = 0
    signature: str | None = None
    modifiers: str | None = None
    container: str | None = None
    receiver: str | None = None
    block_depth: int | None = None
    pending: bool = False
    header: str = ""
    body: list[tuple[int, str]] = field(default_factory=list)


class KotlinAdapter:
    language = "kotlin"
    name = "kotlin-heuristic"
    source_suffixes = [".kt", ".kts"]
    supports_incremental = True

    def check(self) -> dict[str, Any]:
        return {
            "ok": True,
            "adapter": self.name,
            "ready": True,
            "indexer_source": __file__,
            "note": "эвристический разбор без компилятора Kotlin",
        }

    def index(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        del classpath
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise AdapterUnavailable(f"каталог проекта не найден: {root}")

        roots = _resolve_roots(root, source_roots)
        files = _discover(roots)
        entries, parsed, diagnostics = _parse_files(root, roots, files)
        return self._payload(
            root=root,
            roots=roots,
            entries=entries,
            parsed=parsed,
            context=(),
            diagnostics=diagnostics,
        )

    def index_files(
        self,
        root: str | Path,
        files: Iterable[str | Path],
        *,
        context: Iterable[CodeSymbol] = (),
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        """Разобрать только изменённые файлы; `context` — для разрешения вызовов."""
        del classpath
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise AdapterUnavailable(f"каталог проекта не найден: {root}")

        roots = _resolve_roots(root, source_roots)
        requested: list[Path] = []
        for item in files:
            path = Path(item).expanduser()
            if not path.is_absolute():
                path = root / path
            path = path.resolve()
            if not any(_is_under(path, base) for base in roots):
                raise AdapterUnavailable(f"файл вне источниковых каталогов: {path}")
            if path.is_file():
                requested.append(path)

        entries, parsed, diagnostics = _parse_files(root, roots, requested)
        return self._payload(
            root=root,
            roots=roots,
            entries=entries,
            parsed=parsed,
            context=context,
            diagnostics=diagnostics,
        )

    def _payload(
        self,
        *,
        root: Path,
        roots: list[Path],
        entries: list[dict[str, Any]],
        parsed: list[dict[str, Any]],
        context: Iterable[CodeSymbol],
        diagnostics: list[dict[str, Any]],
    ) -> IndexPayload:
        symbols: list[CodeSymbol] = []
        seen_ids: set[str] = set()
        for item in parsed:
            module_symbol = item["symbol"]
            symbols.append(module_symbol)
            seen_ids.add(module_symbol.id)
            for decl in item["decls"]:
                if decl.id in seen_ids:
                    continue
                seen_ids.add(decl.id)
                symbols.append(
                    CodeSymbol(
                        id=decl.id,
                        language="kotlin",
                        kind=decl.kind,
                        name=decl.name,
                        qualified_name=decl.id,
                        owner_id=decl.owner,
                        signature=decl.signature,
                        file_path=decl.file_path,
                        start_line=decl.start,
                        end_line=decl.end or decl.start,
                        module=decl.group,
                        modifiers=decl.modifiers,
                    )
                )
        all_symbols = [*context, *symbols]
        by_id = {symbol.id: symbol for symbol in all_symbols}
        by_name: dict[str, list[CodeSymbol]] = {}
        for symbol in all_symbols:
            if symbol.kind == "module":
                continue
            by_name.setdefault(symbol.name, []).append(symbol)

        calls: list[CallEdge] = []
        relations: list[CodeRelation] = []

        for item in parsed:
            relative = item["relative"]
            package = item["package"]
            module = item["module"]

            for imported, alias in item["imports"]:
                relations.append(
                    CodeRelation(
                        from_id=f"file:{relative}",
                        to_id=alias or imported,
                        kind="import",
                        file_path=relative,
                        line=item["import_lines"].get(imported, 0),
                    )
                )

            for decl in item["decls"]:
                if decl.kind not in ("class", "interface", "object", "enum", "annotation"):
                    continue
                for target in _super_types(decl):
                    relations.append(
                        CodeRelation(
                            from_id=decl.id,
                            to_id=target,
                            kind="extends",
                            file_path=relative,
                            line=decl.start,
                        )
                    )

            for decl in item["decls"]:
                if decl.kind not in ("function", "method", "property"):
                    continue
                caller = decl.id
                for line_no, masked in decl.body:
                    for match in CALL_RE.finditer(masked):
                        name = match.group(1)
                        if name in CALL_KEYWORDS or name.split(".")[-1] in CALL_KEYWORDS:
                            continue
                        if line_no == decl.start and name.split(".")[-1] == decl.name:
                            continue
                        target = _resolve_call(name, decl, package, by_id, by_name)
                        column = match.start() + 1
                        if target is None:
                            hint = _hint(name, decl, package, by_name)
                            calls.append(
                                CallEdge(
                                    caller_id=caller,
                                    callee_id=None,
                                    callee_hint=hint,
                                    resolution="unresolved",
                                    dispatch=None,
                                    file_path=relative,
                                    line=line_no,
                                    column=column,
                                )
                            )
                        else:
                            calls.append(
                                CallEdge(
                                    caller_id=caller,
                                    callee_id=target,
                                    callee_hint=None,
                                    resolution="exact",
                                    dispatch="direct",
                                    file_path=relative,
                                    line=line_no,
                                    column=column,
                                )
                            )

        return IndexPayload(
            language=self.language,
            adapter=self.name,
            root=str(root),
            files=entries,
            symbols=symbols,
            calls=calls,
            relations=relations,
            diagnostics=diagnostics,
            note=(
                "Kotlin: эвристический разбор; разрешены однозначные цели, "
                "остальные вызовы — unresolved"
            ),
            source_roots=[_relative(root, item) for item in roots],
            classpath=[],
            source_suffixes=list(self.source_suffixes),
        )


def _resolve_roots(root: Path, source_roots: list[str | Path] | None) -> list[Path]:
    if not source_roots:
        return [root]
    result: list[Path] = []
    for item in source_roots:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if path.is_dir() and path not in result:
            result.append(path)
    return result or [root]


def _discover(roots: Iterable[Path]) -> list[Path]:
    seen: set[Path] = set()
    files: list[Path] = []
    include = include_fixtures()
    for root in roots:
        inside_fixtures = FIXTURE_DIR in root.parts
        for current, directories, names in os.walk(root):
            directories[:] = [
                name
                for name in directories
                if name not in SKIP_DIRS and not name.startswith(".")
            ]
            if not include and not inside_fixtures:
                directories[:] = [name for name in directories if name != FIXTURE_DIR]
            for name in names:
                if not name.endswith(SUFFIXES):
                    continue
                path = Path(current) / name
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                files.append(resolved)
    return sorted(files)


def _parse_files(
    root: Path,
    roots: list[Path],
    files: Iterable[Path],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    parsed: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []

    for path in files:
        relative = _relative(root, path)
        base = _containing_root(path, roots)
        inside = path.relative_to(base) if base else Path(path.name)
        group = inside.parts[0] if len(inside.parts) > 1 else "root"
        try:
            data = path.read_bytes()
        except OSError as error:
            diagnostics.append(
                {
                    "severity": "error",
                    "message": f"не удалось прочитать файл: {error}",
                    "file": relative,
                    "line": None,
                }
            )
            continue
        entries.append(
            {
                "path": relative,
                "module": group,
                "hash": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            diagnostics.append(
                {
                    "severity": "error",
                    "message": "файл не в UTF-8",
                    "file": relative,
                    "line": None,
                }
            )
            continue

        masked = _mask(text)
        package = _package(masked)
        module = package or _module_from_path(inside)
        module_symbol = CodeSymbol(
            id=f"file:{relative}",
            language="kotlin",
            kind="module",
            name=Path(relative).stem,
            qualified_name=f"file:{relative}",
            owner_id=None,
            signature=None,
            file_path=relative,
            start_line=1,
            end_line=max(1, text.count("\n") + 1),
            module=module,
            modifiers=None,
        )
        decls = _declarations(relative, module, group, masked)
        imports, import_lines = _imports(masked)

        parsed.append(
            {
                "relative": relative,
                "package": package,
                "module": module,
                "symbol": module_symbol,
                "decls": decls,
                "imports": imports,
                "import_lines": import_lines,
            }
        )

    return entries, parsed, diagnostics


def _declarations(
    relative: str,
    module: str,
    group: str,
    masked: str,
) -> list[_Decl]:
    lines = masked.splitlines()
    decls: list[_Decl] = []
    stack: list[_Decl] = []
    depth = 0
    pending: _Decl | None = None
    pending_parens = 0

    for number, line in enumerate(lines, 1):
        if pending is not None:
            pending.header += " " + line.strip()
            pending_parens += line.count("(") - line.count(")")
            if "{" in line:
                pending.block_depth = depth + line.count("{")
                stack.append(pending)
                decls.append(pending)
                pending.pending = False
                pending = None
            elif pending_parens <= 0 and (
                "=" in line or line.strip().endswith((")", ";"))
            ):
                pending.end = number
                decls.append(pending)
                pending = None
        else:
            match = DECL_RE.match(line)
            if match:
                decl = _make_decl(match, relative, module, group, stack, number, line)
                if decl is not None:
                    has_block = "{" in line
                    parens = line.count("(") - line.count(")")
                    if has_block:
                        decl.block_depth = depth + line.count("{")
                        stack.append(decl)
                        decls.append(decl)
                    elif decl.kind in ("class", "interface", "object", "enum", "annotation") and (
                        parens > 0 or line.rstrip().endswith((",", ":", "("))
                    ):
                        pending = decl
                        pending_parens = parens
                    else:
                        decl.end = number
                        decls.append(decl)

        for char in line:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                while stack and stack[-1].block_depth is not None and depth < stack[-1].block_depth:
                    done = stack.pop()
                    done.end = max(done.start, number)

    for decl in stack:
        decl.end = max(decl.start, len(lines))

    for decl in decls:
        if not decl.end:
            decl.end = decl.start
        decl.body = [
            (index, lines[index - 1])
            for index in range(decl.start, min(decl.end, len(lines)) + 1)
        ]
    return decls


def _make_decl(
    match: re.Match[str],
    relative: str,
    module: str,
    group: str,
    stack: list[_Decl],
    line: int,
    line_text: str,
) -> _Decl | None:
    modifiers = " ".join(match.group(1).split()) or None
    container = stack[-1].id if stack else None
    group_name = match.group(2)
    function_receiver = match.group(4)
    function_name = match.group(5)
    property_kind = match.group(6)
    property_name = match.group(7)
    alias_name = match.group(8)
    header = line_text.strip()

    if group_name:
        raw = group_name
        name = match.group(3) or ""
        if not name:
            if "companion" in (modifiers or ""):
                name = "Companion"
            else:
                return None
        if "enum" in (modifiers or ""):
            kind = "enum"
        elif "annotation" in (modifiers or ""):
            kind = "annotation"
        elif raw == "interface":
            kind = "interface"
        elif raw == "object":
            kind = "object"
        else:
            kind = "class"
        identifier = f"{container}.{name}" if container else f"{module}.{name}"
        return _Decl(
            id=identifier,
            kind=kind,
            name=name,
            module=module,
            group=group,
            file_path=relative,
            owner=container,
            start=line,
            modifiers=modifiers,
            container=container,
            header=header,
        )

    if function_name:
        name = function_name
        identifier = f"{container}.{name}" if container else f"{module}.{name}"
        if function_receiver:
            identifier = f"{container}.{name}" if container else f"{module}.{name}"
        signature = _signature(line_text)
        return _Decl(
            id=identifier,
            kind="method" if container else "function",
            name=name,
            module=module,
            group=group,
            file_path=relative,
            owner=container,
            start=line,
            signature=signature,
            modifiers=modifiers,
            container=container,
            receiver=function_receiver,
            header=header,
        )

    if property_name:
        if stack and stack[-1].kind in ("function", "method", "property"):
            return None
        name = property_name
        identifier = f"{container}.{name}" if container else f"{module}.{name}"
        return _Decl(
            id=identifier,
            kind="property",
            name=name,
            module=module,
            group=group,
            file_path=relative,
            owner=container,
            start=line,
            modifiers=modifiers,
            container=container,
            header=header,
        )

    if alias_name:
        identifier = f"{container}.{alias_name}" if container else f"{module}.{alias_name}"
        return _Decl(
            id=identifier,
            kind="typealias",
            name=alias_name,
            module=module,
            group=group,
            file_path=relative,
            owner=container,
            start=line,
            modifiers=modifiers,
            container=container,
            header=header,
        )

    return None


def _signature(header: str) -> str | None:
    text = header
    start = text.find("fun")
    if start >= 0:
        text = text[start:]
    for stop in ("{", "="):
        if stop in text:
            text = text.split(stop, 1)[0]
    text = " ".join(text.split())
    return text[:200] or None


def _package(masked: str) -> str:
    match = PACKAGE_RE.search(masked)
    return match.group(1) if match else ""


def _imports(masked: str) -> tuple[list[tuple[str, str | None]], dict[str, int]]:
    imports: list[tuple[str, str | None]] = []
    lines: dict[str, int] = {}
    for match in IMPORT_RE.finditer(masked):
        imported = match.group(1)
        alias = match.group(2)
        imports.append((imported, alias))
        lines[imported] = masked.count("\n", 0, match.start()) + 1
    return imports, lines


def _super_types(decl: _Decl) -> list[str]:
    header = " ".join(decl.header.split())
    colon = _top_level_colon(header)
    if colon < 0:
        return []
    tail = header[colon + 1 :].split("{", 1)[0]
    result: list[str] = []
    for part in _split_top(tail):
        candidate = re.match(r"\s*([A-Za-z_][\w.]*)", part)
        if candidate:
            result.append(candidate.group(1))
    return result


def _top_level_colon(text: str) -> int:
    depth = 0
    for index, char in enumerate(text):
        if char in "(<[":
            depth += 1
        elif char in ")>]":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            return index
    return -1


def _split_top(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "(<[":
            depth += 1
        elif char in ")>]":
            depth = max(0, depth - 1)
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current))
    return parts


def _resolve_call(
    name: str,
    decl: _Decl,
    package: str,
    by_id: dict[str, CodeSymbol],
    by_name: dict[str, list[CodeSymbol]],
) -> str | None:
    if name in by_id and name != decl.id:
        return name
    container = decl.container
    receiver = decl.receiver
    prefixes = [container, package, decl.module]
    if receiver:
        prefixes.extend([f"{package}.{receiver}" if package else receiver, receiver])
    for prefix in prefixes:
        if prefix:
            candidate = f"{prefix}.{name}"
            if candidate in by_id and candidate != decl.id:
                return candidate
    suffix = "." + name
    matches = [symbol.id for symbol in by_id.values() if symbol.id.endswith(suffix)]
    if len(matches) == 1 and matches[0] != decl.id:
        return matches[0]
    if "." in name:
        return None
    simple = name
    candidates = [symbol.id for symbol in by_name.get(simple, []) if symbol.id != decl.id]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _hint(
    name: str,
    decl: _Decl,
    package: str,
    by_name: dict[str, list[CodeSymbol]],
) -> str:
    simple = name.split(".")[-1]
    count = len(by_name.get(simple, []))
    context = decl.container or package or decl.module
    if count > 1:
        return f"{context}.{name} (неоднозначно: {count})"
    return f"{context}.{name}"


def _mask(text: str) -> str:
    """Заменяет комментарии и строки пробелами, сохраняя переводы строк."""
    out = list(text)
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] != "\n":
                out[index] = " "
                index += 1
        elif char == "/" and index + 1 < length and text[index + 1] == "*":
            depth = 1
            out[index] = out[index + 1] = " "
            index += 2
            while index < length and depth:
                if text.startswith("/*", index):
                    depth += 1
                    out[index] = out[index + 1] = " "
                    index += 2
                elif text.startswith("*/", index):
                    depth -= 1
                    out[index] = out[index + 1] = " "
                    index += 2
                else:
                    if text[index] != "\n":
                        out[index] = " "
                    index += 1
        elif text.startswith('"""', index):
            out[index] = out[index + 1] = out[index + 2] = " "
            index += 3
            while index < length and not text.startswith('"""', index):
                if text[index] != "\n":
                    out[index] = " "
                index += 1
            for offset in range(index, min(index + 3, length)):
                out[offset] = " "
            index += 3
        elif char in ('"', "'"):
            quote = char
            out[index] = " "
            index += 1
            while index < length and text[index] != quote and text[index] != "\n":
                if text[index] == "\\" and index + 1 < length:
                    out[index] = out[index + 1] = " "
                    index += 2
                    continue
                out[index] = " "
                index += 1
            if index < length and text[index] == quote:
                out[index] = " "
                index += 1
        else:
            index += 1
    return "".join(out)


def _module_from_path(inside: Path) -> str:
    parts = list(inside.with_suffix("").parts)
    if not parts:
        return "root"
    return ".".join(parts)


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def _containing_root(path: Path, roots: list[Path]) -> Path | None:
    for root in roots:
        if _is_under(path, root):
            return root
    return None


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False
