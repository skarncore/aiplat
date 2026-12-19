"""C/C++-адаптер: эвристический граф кода без компилятора.

Парсер маскирует комментарии, строки и директивы препроцессора, находит
пространства имён, классы/структуры/объединения, перечисления, поля,
функции и методы (включая определения вне класса), а также вызовы по тексту.
Разрешаются только однозначные цели; остальное помечается ``unresolved``.
Компилятор и `compile_commands.json` не требуются.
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

SUFFIXES = (
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".cxx",
    ".hpp",
    ".hh",
    ".hxx",
)

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "build",
    "out",
    "dist",
    "target",
    "__pycache__",
    ".cache",
    ".idea",
    ".vs",
}

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"\n]+)[>"]')
NAMESPACE_RE = re.compile(
    r"^\s*(?:inline\s+)?namespace\s*([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)?\s*(.*)$"
)
ENUM_RE = re.compile(
    r"^\s*(?:typedef\s+)?enum(?:\s+(?:class|struct))?\s*([A-Za-z_]\w*)?"
    r"\s*(?::[^{;]+)?\s*(.*)$"
)
CLASS_RE = re.compile(
    r"^\s*(?:(?:static|inline|virtual|constexpr|friend|typedef)\s+)*"
    r"(class|struct|union)\s+(?:[A-Z_][A-Z0-9_]*\s+)?"
    r"([A-Za-z_]\w*)\b(.*)$"
)
FUNC_RE = re.compile(
    r"(?<![\w:])((?:~?[A-Za-z_]\w*::)*~?[A-Za-z_]\w*)\s*\("
)
CALL_RE = re.compile(
    r"(?<![\w.>:])((?:~?[A-Za-z_]\w*(?:::|\.|->))*~?[A-Za-z_]\w*)\s*\("
)
FIELD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|const|constexpr|mutable|volatile)\s+)*"
    r"([A-Za-z_][\w:<>,\s*&]*?)\s+([A-Za-z_]\w*)\s*"
    r"(?:\[[^\]]*\])?\s*(?:=[^;{}]*)?;\s*$"
)

MODIFIERS = (
    "static",
    "inline",
    "virtual",
    "explicit",
    "constexpr",
    "consteval",
    "extern",
    "friend",
    "mutable",
)

CALL_KEYWORDS = {
    "if",
    "else",
    "for",
    "while",
    "do",
    "switch",
    "case",
    "catch",
    "try",
    "return",
    "throw",
    "new",
    "delete",
    "sizeof",
    "alignof",
    "decltype",
    "typeid",
    "static_cast",
    "dynamic_cast",
    "reinterpret_cast",
    "const_cast",
    "noexcept",
    "requires",
    "operator",
    "co_await",
    "co_return",
    "co_yield",
    "static_assert",
    "defined",
    "va_start",
    "va_arg",
    "va_end",
    "va_copy",
    "asm",
    "__asm__",
}

FIELD_SKIP = {
    "using",
    "typedef",
    "friend",
    "static_assert",
    "return",
    "public",
    "private",
    "protected",
    "template",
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
    header: str = ""
    bases: list[str] = field(default_factory=list)
    body: list[tuple[int, str]] = field(default_factory=list)
    body_start: int = 0
    block_depth: int | None = None
    emit: bool = True


class CppAdapter:
    language = "cpp"
    name = "cpp-heuristic"
    source_suffixes = list(SUFFIXES)
    supports_incremental = True

    def check(self) -> dict[str, Any]:
        return {
            "ok": True,
            "adapter": self.name,
            "ready": True,
            "indexer_source": __file__,
            "note": "эвристический разбор C/C++ без компилятора и compile_commands",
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
            if module_symbol.id not in seen_ids:
                seen_ids.add(module_symbol.id)
                symbols.append(module_symbol)

        decl_order: list[str] = []
        decl_by_id: dict[str, _Decl] = {}
        for item in parsed:
            for decl in item["decls"]:
                if not decl.emit:
                    continue
                previous = decl_by_id.get(decl.id)
                if previous is None:
                    decl_by_id[decl.id] = decl
                    decl_order.append(decl.id)
                elif decl.body and not previous.body:
                    # Определение информативнее прототипа в заголовке.
                    decl_by_id[decl.id] = decl
        for identifier in decl_order:
            if identifier in seen_ids:
                continue
            seen_ids.add(identifier)
            decl = decl_by_id[identifier]
            symbols.append(
                CodeSymbol(
                    id=decl.id,
                    language="cpp",
                    kind=decl.kind,
                    name=decl.name,
                    qualified_name=decl.id,
                    owner_id=decl.owner,
                    signature=decl.signature,
                    file_path=decl.file_path,
                    start_line=decl.start,
                    end_line=decl.end or decl.start,
                    module=decl.module,
                    modifiers=decl.modifiers,
                )
            )

        all_symbols = [*context, *symbols]
        by_id = {symbol.id: symbol for symbol in all_symbols}
        by_name: dict[str, list[CodeSymbol]] = {}
        for symbol in all_symbols:
            if symbol.kind in ("module", "field"):
                continue
            by_name.setdefault(symbol.name, []).append(symbol)
        file_paths = {item["path"] for item in entries}

        calls: list[CallEdge] = []
        relations: list[CodeRelation] = []

        for item in parsed:
            relative = item["relative"]
            module = item["module"]

            for target, line_no, system in item["includes"]:
                if system:
                    continue
                resolved = _resolve_include(relative, target, file_paths)
                if resolved is None:
                    continue
                relations.append(
                    CodeRelation(
                        from_id=f"file:{relative}",
                        to_id=f"file:{resolved}",
                        kind="import",
                        file_path=relative,
                        line=line_no,
                    )
                )

            for decl in item["decls"]:
                if decl.kind in ("class", "struct", "union"):
                    for base in decl.bases:
                        target = _resolve_base(base, decl, module, by_id, by_name)
                        relations.append(
                            CodeRelation(
                                from_id=decl.id,
                                to_id=target,
                                kind="extends",
                                file_path=relative,
                                line=decl.start,
                            )
                        )
                if decl.kind not in ("function", "method", "constructor", "destructor"):
                    continue
                for line_no, masked in decl.body:
                    for match in CALL_RE.finditer(masked):
                        name = match.group(1)
                        simple = _last_name(name)
                        if simple in CALL_KEYWORDS:
                            continue
                        target = _resolve_call(name, decl, module, by_id, by_name)
                        column = match.start() + 1
                        if target is None:
                            calls.append(
                                CallEdge(
                                    caller_id=decl.id,
                                    callee_id=None,
                                    callee_hint=_hint(name, decl, by_name),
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
                                    caller_id=decl.id,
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
                "C/C++: эвристический разбор; разрешены однозначные цели, "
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
                if name not in SKIP_DIRS
                and not name.startswith(".")
                and not name.startswith("cmake-build-")
            ]
            if not include and not inside_fixtures:
                directories[:] = [name for name in directories if name != FIXTURE_DIR]
            for name in names:
                if not name.endswith(SUFFIXES):
                    continue
                path = (Path(current) / name).resolve()
                if path in seen:
                    continue
                seen.add(path)
                files.append(path)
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
                "module": Path(relative).stem,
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

        lines = text.splitlines()
        includes = [
            (match.group(2), line_no, match.group(1) == "<")
            for line_no, line in enumerate(lines, 1)
            for match in [INCLUDE_RE.match(line)]
            if match
        ]
        masked = _mask(text)
        module = Path(relative).stem
        module_symbol = CodeSymbol(
            id=f"file:{relative}",
            language="cpp",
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
        parsed.append(
            {
                "relative": relative,
                "module": module,
                "symbol": module_symbol,
                "decls": decls,
                "includes": includes,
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
        stripped = line.strip()

        if pending is not None:
            pending.header += " " + stripped
            pending_parens += line.count("(") - line.count(")")
            if "{" in line:
                pending.block_depth = depth + line.count("{")
                pending.body_start = number if _is_callable(pending.kind) else 0
                stack.append(pending)
                decls.append(pending)
                pending = None
            elif ";" in line and pending_parens <= 0 and "{" not in line:
                pending.end = number
                decls.append(pending)
                pending = None
        elif stripped:
            nav = _namespace_decl(line, stack, relative, module, group, number)
            if nav is not None:
                decl = nav
                if "{" in line:
                    decl.block_depth = depth + line.count("{")
                    stack.append(decl)
                    if decl.emit:
                        decls.append(decl)
                elif ";" not in line:
                    pending = decl
                    pending_parens = 0
            else:
                decl = _type_decl(line, stack, relative, module, group, number)
                if decl is not None:
                    if "{" in line:
                        decl.block_depth = depth + line.count("{")
                        stack.append(decl)
                        decls.append(decl)
                    elif ";" not in line:
                        pending = decl
                        pending_parens = 0
                elif not _inside_callable(stack):
                    decl = _function_decl(
                        line, stack, relative, module, group, number
                    )
                    if decl is not None:
                        if "{" in line:
                            decl.block_depth = depth + line.count("{")
                            decl.body_start = number
                            stack.append(decl)
                            decls.append(decl)
                        elif ";" in line:
                            decl.end = number
                            decls.append(decl)
                        else:
                            pending = decl
                            pending_parens = line.count("(") - line.count(")")
                    elif stack and stack[-1].kind in ("class", "struct", "union"):
                        field = _field_decl(
                            line, stack, relative, module, group, number
                        )
                        if field is not None:
                            field.end = number
                            decls.append(field)

        for char in line:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                while (
                    stack
                    and stack[-1].block_depth is not None
                    and depth < stack[-1].block_depth
                ):
                    done = stack.pop()
                    done.end = max(done.start, number)

    for decl in stack:
        decl.end = max(decl.start, len(lines))

    for decl in decls:
        if not decl.end:
            decl.end = decl.start
        if not _is_callable(decl.kind) or not decl.body_start:
            continue
        body: list[tuple[int, str]] = []
        stop = min(decl.end, len(lines))
        for index in range(decl.body_start, stop + 1):
            raw = lines[index - 1]
            if index == decl.body_start:
                brace = raw.find("{")
                if brace >= 0:
                    raw = raw[brace + 1 :]
            body.append((index, raw))
        decl.body = body
    return decls


def _namespace_decl(
    line: str,
    stack: list[_Decl],
    relative: str,
    module: str,
    group: str,
    line_no: int,
) -> _Decl | None:
    match = NAMESPACE_RE.match(line)
    if not match:
        return None
    raw = match.group(1)
    rest = match.group(2) or ""
    if ";" in rest and "{" not in rest:
        return None
    parent = stack[-1].id if stack and stack[-1].kind == "namespace" else None
    name = raw or ""
    if not name:
        identifier = parent or module
        return _Decl(
            id=identifier,
            kind="namespace",
            name="(anonymous)",
            module=module,
            group=group,
            file_path=relative,
            owner=parent,
            start=line_no,
            container=parent,
            header=line.strip(),
            emit=False,
        )
    normalized = name.replace("::", ".")
    identifier = f"{parent}.{normalized}" if parent else normalized
    return _Decl(
        id=identifier,
        kind="namespace",
        name=name,
        module=module,
        group=group,
        file_path=relative,
        owner=parent,
        start=line_no,
        container=parent,
        header=line.strip(),
    )


def _type_decl(
    line: str,
    stack: list[_Decl],
    relative: str,
    module: str,
    group: str,
    line_no: int,
) -> _Decl | None:
    container = _container(stack)
    enum_match = ENUM_RE.match(line)
    if enum_match:
        name = enum_match.group(1)
        rest = enum_match.group(2) or ""
        if not name or ("{" not in rest and ";" in rest):
            return None
        prefix = container or module
        identifier = f"{prefix}.{name}"
        return _Decl(
            id=identifier,
            kind="enum",
            name=name,
            module=container or module,
            group=group,
            file_path=relative,
            owner=container,
            start=line_no,
            container=container,
            header=line.strip(),
        )

    match = CLASS_RE.match(line)
    if not match:
        return None
    raw_kind, name, rest = match.group(1), match.group(2), match.group(3) or ""
    if ";" in rest and "{" not in rest and ":" not in rest:
        # Предварительное объявление class Foo; не создаём символ.
        return None
    if ";" in rest and "{" not in rest and ":" in rest:
        # class Foo : Base; — тоже предварительное объявление.
        return None
    prefix = container or module
    identifier = f"{prefix}.{name}"
    bases = _bases(rest)
    return _Decl(
        id=identifier,
        kind=raw_kind,
        name=name,
        module=container or module,
        group=group,
        file_path=relative,
        owner=container,
        start=line_no,
        container=container,
        header=line.strip(),
        bases=bases,
    )


def _function_decl(
    line: str,
    stack: list[_Decl],
    relative: str,
    module: str,
    group: str,
    line_no: int,
) -> _Decl | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("typedef", "using", "static_assert")):
        return None
    match = FUNC_RE.search(line)
    if not match:
        return None
    qname = match.group(1)
    prefix = line[: match.start()].strip()
    simple = _last_name(qname)
    if simple in CALL_KEYWORDS:
        return None
    if _looks_like_control(prefix):
        return None
    if _looks_like_assignment(prefix):
        return None
    if prefix and not _looks_like_type_prefix(prefix):
        return None
    if not prefix and not _is_constructor_name(qname, stack):
        return None

    container_decl = stack[-1] if stack else None
    container = container_decl.id if container_decl else None
    namespace_prefix = stack[-1].id if stack and stack[-1].kind == "namespace" else None
    owner: str | None
    if "::" in qname:
        parts = qname.split("::")
        qualifier = ".".join(parts[:-1])
        if container and container_decl and container_decl.kind == "namespace":
            owner = f"{container}.{qualifier}"
        elif namespace_prefix:
            owner = f"{namespace_prefix}.{qualifier}"
        elif len(parts) > 2:
            owner = qualifier
        else:
            owner = f"{module}.{qualifier}"
        kind = "method"
        if simple.lstrip("~") == _last_name(qualifier):
            kind = "destructor" if simple.startswith("~") else "constructor"
        if kind == "destructor":
            owner_for_symbol = owner
        else:
            owner_for_symbol = owner
    else:
        owner_for_symbol = container or namespace_prefix or module
        if container_decl is not None and container_decl.kind in ("class", "struct", "union"):
            if simple.lstrip("~") == container_decl.name:
                kind = "destructor" if simple.startswith("~") else "constructor"
            else:
                kind = "method"
        else:
            kind = "function"

    identifier = f"{owner_for_symbol}.{simple}"
    signature = _signature(stripped)
    modifiers = _modifiers(prefix)
    return _Decl(
        id=identifier,
        kind=kind,
        name=simple,
        module=container or namespace_prefix or module,
        group=group,
        file_path=relative,
        owner=owner_for_symbol,
        start=line_no,
        signature=signature,
        modifiers=modifiers,
        container=owner_for_symbol,
        header=stripped,
    )


def _field_decl(
    line: str,
    stack: list[_Decl],
    relative: str,
    module: str,
    group: str,
    line_no: int,
) -> _Decl | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("}"):
        return None
    if any(stripped.startswith(word) for word in FIELD_SKIP):
        return None
    if "(" in stripped or ")" in stripped:
        return None
    match = FIELD_RE.match(line)
    if not match:
        return None
    raw_type, name = match.group(1).strip(), match.group(2)
    if not raw_type or raw_type in FIELD_SKIP or name in CALL_KEYWORDS:
        return None
    container = stack[-1]
    if container.kind not in ("class", "struct", "union"):
        return None
    identifier = f"{container.id}.{name}"
    return _Decl(
        id=identifier,
        kind="field",
        name=name,
        module=container.id,
        group=group,
        file_path=relative,
        owner=container.id,
        start=line_no,
        signature=f"{raw_type} {name}",
        container=container.id,
        header=stripped,
    )


def _bases(rest: str) -> list[str]:
    if ":" not in rest:
        return []
    tail = rest.split(":", 1)[1].split("{", 1)[0]
    result: list[str] = []
    for part in _split_top(tail):
        cleaned = part.strip()
        cleaned = re.sub(
            r"^(?:public|protected|private|virtual)\s+", "", cleaned
        )
        cleaned = re.sub(
            r"^(?:public|protected|private|virtual)\s+", "", cleaned
        )
        cleaned = re.sub(r"<.*>$", "", cleaned).strip()
        candidate = re.search(r"([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*$", cleaned)
        if candidate:
            result.append(candidate.group(1))
    return result


def _signature(header: str) -> str | None:
    text = header
    for stop in ("{", ";"):
        if stop in text:
            text = text.split(stop, 1)[0]
    text = " ".join(text.split())
    return text[:200] or None


def _modifiers(prefix: str) -> str | None:
    words = [word for word in MODIFIERS if re.search(rf"\b{word}\b", prefix)]
    return " ".join(words) or None


def _looks_like_control(prefix: str) -> bool:
    first = prefix.split()[0] if prefix.split() else ""
    return first in CALL_KEYWORDS or first in {"public", "private", "protected"}


def _looks_like_assignment(prefix: str) -> bool:
    return "=" in prefix and "==" not in prefix


def _looks_like_type_prefix(prefix: str) -> bool:
    if "=" in prefix:
        return False
    if ";" in prefix or "{" in prefix or "}" in prefix:
        return False
    return bool(re.search(r"[A-Za-z_*\]]", prefix))


def _is_constructor_name(qname: str, stack: list[_Decl]) -> bool:
    if "::" in qname:
        parts = qname.split("::")
        return parts[-1].lstrip("~") == parts[-2].lstrip("~")
    if not stack or stack[-1].kind not in ("class", "struct", "union"):
        return False
    return qname.lstrip("~") == stack[-1].name


def _is_callable(kind: str) -> bool:
    return kind in ("function", "method", "constructor", "destructor")


def _inside_callable(stack: list[_Decl]) -> bool:
    return any(_is_callable(item.kind) for item in stack)


def _container(stack: list[_Decl]) -> str | None:
    if not stack:
        return None
    if stack[-1].kind in ("namespace", "class", "struct", "union", "enum"):
        return stack[-1].id
    return None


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


def _normalize_qname(name: str) -> str:
    normalized = name.replace("::", ".").replace("->", ".")
    if normalized.startswith("this."):
        normalized = normalized[5:]
    return normalized.lstrip(".")


def _last_name(name: str) -> str:
    return _normalize_qname(name).split(".")[-1]


def _resolve_call(
    name: str,
    decl: _Decl,
    module: str,
    by_id: dict[str, CodeSymbol],
    by_name: dict[str, list[CodeSymbol]],
) -> str | None:
    normalized = _normalize_qname(name)
    if normalized in by_id:
        symbol = by_id[normalized]
        constructor = f"{symbol.id}.{symbol.name}"
        if symbol.kind in ("class", "struct", "union") and constructor in by_id:
            return constructor
        if symbol.id != decl.id:
            return symbol.id
    prefixes = [decl.container, decl.module, module]
    for prefix in prefixes:
        if not prefix:
            continue
        candidate = f"{prefix}.{normalized}"
        if candidate in by_id and candidate != decl.id:
            symbol = by_id[candidate]
            constructor = f"{symbol.id}.{symbol.name}"
            if symbol.kind in ("class", "struct", "union") and constructor in by_id:
                return constructor
            return symbol.id
    suffix = "." + normalized
    matches = [
        symbol.id
        for symbol in by_id.values()
        if symbol.id != decl.id and symbol.id.endswith(suffix)
    ]
    if len(matches) == 1:
        return matches[0]
    simple = normalized.split(".")[-1]
    candidates = [symbol for symbol in by_name.get(simple, []) if symbol.id != decl.id]
    if not candidates:
        return None
    classes = [symbol for symbol in candidates if symbol.kind in ("class", "struct", "union")]
    if len(classes) == 1:
        constructor = f"{classes[0].id}.{classes[0].name}"
        if constructor in by_id:
            others = [symbol for symbol in candidates if symbol.id == constructor or symbol.id == classes[0].id]
            if len(others) == len(candidates):
                return constructor
    if len(candidates) == 1:
        return candidates[0].id
    return None


def _resolve_base(
    base: str,
    decl: _Decl,
    module: str,
    by_id: dict[str, CodeSymbol],
    by_name: dict[str, list[CodeSymbol]],
) -> str:
    normalized = _normalize_qname(base)
    if normalized in by_id:
        return normalized
    for prefix in (decl.container, decl.module, module):
        if prefix and f"{prefix}.{normalized}" in by_id:
            return f"{prefix}.{normalized}"
    simple = normalized.split(".")[-1]
    candidates = [
        symbol
        for symbol in by_name.get(simple, [])
        if symbol.kind in ("class", "struct", "union")
    ]
    if len(candidates) == 1:
        return candidates[0].id
    return base


def _hint(name: str, decl: _Decl, by_name: dict[str, list[CodeSymbol]]) -> str:
    simple = _last_name(name)
    count = len(by_name.get(simple, []))
    context = decl.container or decl.module
    if count > 1:
        return f"{context}.{name} (неоднозначно: {count})"
    return f"{context}.{name}"


def _resolve_include(
    relative: str, target: str, file_paths: set[str]
) -> str | None:
    from posixpath import normpath

    candidate = normpath(f"{Path(relative).parent.as_posix()}/{target}")
    if candidate.startswith("./"):
        candidate = candidate[2:]
    if candidate in file_paths:
        return candidate
    if target in file_paths:
        return target
    matches = [
        path
        for path in file_paths
        if path == target or path.endswith("/" + target)
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _mask(text: str) -> str:
    """Заменяет комментарии, строки и директивы препроцессора пробелами."""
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
            out[index] = out[index + 1] = " "
            index += 2
            while index < length and not (
                text[index] == "*" and index + 1 < length and text[index + 1] == "/"
            ):
                if text[index] != "\n":
                    out[index] = " "
                index += 1
            if index + 1 < length:
                out[index] = out[index + 1] = " "
                index += 2
        elif char == "R" and index + 1 < length and text[index + 1] == '"':
            # C++ raw string: R"delim(...)delim"
            paren = text.find("(", index + 2)
            if paren < 0:
                index += 1
                continue
            delimiter = text[index + 2 : paren]
            closing = f'){delimiter}"'
            end = text.find(closing, paren + 1)
            if end < 0:
                end = length
            else:
                end += len(closing)
            for offset in range(index, min(end, length)):
                if out[offset] != "\n":
                    out[offset] = " "
            index = end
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

    lines = "".join(out).splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            newline = "\n" if line.endswith("\n") else ""
            lines[index] = " " * (len(line) - len(newline)) + newline
    return "".join(lines)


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
