"""Python-адаптер: граф кода через стандартный ``ast``.

Язык динамический, поэтому разрешаются только статически доказуемые вызовы:

* функции и классы текущего модуля;
* импортированные имена, если цель есть в индексе;
* ``self.method(...)`` и ``ClassName().method(...)``;
* функции через импортированный модуль: ``helpers.normalize(...)``.

Всё остальное (атрибуты неизвестных объектов, ``getattr``, фабрики,
monkey-patching, ``super()``) помечается ``unresolved`` — без догадок.

Адаптер не компилирует и не импортирует анализируемый код: только разбор AST.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from .java import AdapterUnavailable
from .models import CallEdge, CodeRelation, CodeSymbol, IndexPayload
from .paths import FIXTURE_DIR, include_fixtures

SKIP_DIRS = {
    "__pycache__",
    "node_modules",
    "venv",
    "env",
    "site-packages",
    "build",
    "dist",
    ".eggs",
    "htmlcov",
}

# Builtins, которые не являются «внешним кодом»: они работают с объектами
# проекта (super, getattr) или динамически создают код. Для них честнее
# оставить unresolved, чем помечать external.
_DYNAMIC_BUILTINS = {
    "super",
    "getattr",
    "setattr",
    "hasattr",
    "isinstance",
    "issubclass",
    "type",
    "vars",
    "globals",
    "locals",
    "eval",
    "exec",
    "compile",
    "__import__",
}
_EXTERNAL_BUILTINS = frozenset(
    name
    for name in dir(builtins)
    if not name.startswith("_") and name not in _DYNAMIC_BUILTINS
)

_ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_ROUTE_FACTORIES = {"FastAPI", "APIRouter", "Flask", "Blueprint"}


@dataclass
class _Sym:
    id: str
    kind: str
    name: str
    node: ast.AST | None
    owner: str | None
    class_id: str | None
    module: str
    group: str
    signature: str | None
    modifiers: str | None
    file_path: str


@dataclass(frozen=True)
class _ProjectNamespace:
    """Имена пакетов проекта для отличения своих импортов от внешних.

    ``top`` — модули верхнего уровня, ``suffixes`` — все суффиксы модулей.
    Суффиксы нужны, когда источник лежит в ``backend/``, а импорт идёт как
    ``from app.config import ...``.
    """

    top: frozenset[str]
    suffixes: frozenset[str]

    def contains(self, target: str) -> bool:
        parts = target.split(".")
        if parts[0] in self.top:
            return True
        for index in range(2, len(parts) + 1):
            if ".".join(parts[:index]) in self.suffixes:
                return True
        return False


class PythonAdapter:
    language = "python"
    name = "ast"
    source_suffixes = [".py"]
    supports_incremental = True

    def index(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise AdapterUnavailable(f"каталог проекта не найден: {root}")

        roots = _resolve_roots(root, source_roots)
        files = _discover(roots)
        file_entries, parsed, diagnostics = _parse_files(root, roots, files)
        symbols = _collect_symbols(parsed)
        return self._payload(
            root=root,
            roots=roots,
            file_entries=file_entries,
            parsed=parsed,
            symbols=symbols,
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
        """Разобрать только указанные файлы, используя символы из ``context``.

        ``context`` — уже сохранённые символы неизменённых файлов. Они нужны
        только для разрешения вызовов и импортов; в результат не попадают.
        ``classpath`` принимается для единого контракта и Python не нужен.
        """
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
            if not any(_is_under(path, source_root) for source_root in roots):
                raise AdapterUnavailable(
                    f"файл вне источниковых каталогов: {path}"
                )
            if not path.is_file():
                raise AdapterUnavailable(f"файл не найден: {path}")
            requested.append(path)

        file_entries, parsed, diagnostics = _parse_files(
            root, roots, sorted(set(requested))
        )
        changed = {entry["path"] for entry in file_entries}
        symbols = _collect_symbols(parsed)
        existing = _context_symbols(root, roots, context, changed)
        return self._payload(
            root=root,
            roots=roots,
            file_entries=file_entries,
            parsed=parsed,
            symbols=symbols,
            context=existing,
            diagnostics=diagnostics,
        )

    def check(self) -> dict[str, object]:
        return {
            "language": self.language,
            "adapter": self.name,
            "python": sys.executable,
            "ready": True,
            "indexer_source": __file__,
        }

    def _payload(
        self,
        *,
        root: Path,
        roots: list[Path],
        file_entries: list[dict[str, Any]],
        parsed: list[tuple[str, str, str, ast.Module]],
        symbols: list[_Sym],
        context: Iterable[_Sym],
        diagnostics: list[dict[str, Any]],
    ) -> IndexPayload:
        all_symbols = [*context, *symbols]
        by_id = {symbol.id: symbol for symbol in all_symbols}
        module_members: dict[str, dict[str, _Sym]] = {}
        class_methods: dict[str, dict[str, _Sym]] = {}
        for symbol in all_symbols:
            if symbol.kind == "module":
                continue
            if symbol.id == f"{symbol.module}.{symbol.name}":
                module_members.setdefault(symbol.module, {})[symbol.name] = symbol
            if symbol.kind == "method" and symbol.class_id:
                class_methods.setdefault(symbol.class_id, {})[symbol.name] = symbol

        calls: list[CallEdge] = []
        relations: list[CodeRelation] = []
        symbols_by_file: dict[str, list[_Sym]] = {}
        aliases_by_file: dict[str, dict[str, str]] = {}
        routers_by_file: dict[str, set[str]] = {}
        for symbol in symbols:
            symbols_by_file.setdefault(symbol.file_path, []).append(symbol)

        module_ids = {
            symbol.id for symbol in all_symbols if symbol.kind == "module"
        }
        suffixes: set[str] = set()
        for module_id in module_ids:
            parts = module_id.split(".")
            for index in range(len(parts)):
                suffixes.add(".".join(parts[index:]))
        namespace = _ProjectNamespace(
            top=frozenset(module_id for module_id in module_ids if "." not in module_id),
            suffixes=frozenset(suffixes),
        )

        for relative, module, _group, tree in parsed:
            aliases, file_relations = _imports(tree, module, relative)
            aliases_by_file[relative] = aliases
            routers_by_file[relative] = _router_names(tree, aliases)
            relations.extend(file_relations)
            module_symbol = by_id[module]

            module_locals = _assigned_names(tree.body)
            for statement in tree.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                for node in _walk_calls(statement):
                    _record(
                        node,
                        caller=module_symbol,
                        cls=None,
                        local_names=module_locals,
                        aliases=aliases,
                        module=module,
                        by_id=by_id,
                        module_members=module_members,
                        class_methods=class_methods,
                        namespace=namespace,
                        file_path=relative,
                        calls=calls,
                    )

            for symbol in symbols_by_file.get(relative, []):
                if symbol.kind not in ("function", "method"):
                    continue
                local_names = _function_locals(symbol.node)
                for node in _walk_calls_in_function(symbol.node):
                    _record(
                        node,
                        caller=symbol,
                        cls=symbol.class_id,
                        local_names=local_names,
                        aliases=aliases,
                        module=module,
                        by_id=by_id,
                        module_members=module_members,
                        class_methods=class_methods,
                        namespace=namespace,
                        file_path=relative,
                        calls=calls,
                    )

        for symbol in symbols:
            routers = routers_by_file.get(symbol.file_path, set())
            relations.extend(_route_relations(symbol, routers))

        for symbol in symbols:
            node = symbol.node
            if symbol.kind != "class" or not isinstance(node, ast.ClassDef):
                continue
            aliases = aliases_by_file.get(symbol.file_path, {})
            for base in node.bases:
                target = _resolve_base(
                    base,
                    module=symbol.module,
                    aliases=aliases,
                    by_id=by_id,
                    module_members=module_members,
                )
                if target is None or target.kind != "class":
                    continue
                relations.append(
                    CodeRelation(
                        symbol.id,
                        target.id,
                        "extends",
                        symbol.file_path,
                        getattr(base, "lineno", 0) or 0,
                    )
                )

        return IndexPayload(
            language=self.language,
            adapter=self.name,
            root=str(root),
            files=file_entries,
            symbols=[
                CodeSymbol(
                    id=symbol.id,
                    language=self.language,
                    kind=symbol.kind,
                    name=symbol.name,
                    qualified_name=symbol.id,
                    owner_id=symbol.owner,
                    signature=symbol.signature,
                    file_path=symbol.file_path,
                    start_line=_start(symbol.node),
                    end_line=_end(symbol.node),
                    module=symbol.group,
                    modifiers=symbol.modifiers,
                )
                for symbol in symbols
            ],
            calls=calls,
            relations=relations,
            diagnostics=diagnostics,
            note=(
                "Python: разрешены только статические вызовы локальных и импортированных "
                "имён; динамические вызовы помечены unresolved"
            ),
            source_roots=[_relative(root, item) for item in roots],
            classpath=[],
            source_suffixes=list(self.source_suffixes),
        )


def _parse_files(
    root: Path,
    roots: list[Path],
    files: Iterable[Path],
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, ast.Module]], list[dict[str, Any]]]:
    file_entries: list[dict[str, Any]] = []
    parsed: list[tuple[str, str, str, ast.Module]] = []
    diagnostics: list[dict[str, Any]] = []

    for path in files:
        relative = _relative(root, path)
        source_root = _containing_root(path, roots)
        inside = path.relative_to(source_root) if source_root else Path(path.name)
        module = _module_name(inside)
        if not module:
            module = (source_root or root).name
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
        file_entries.append(
            {
                "path": relative,
                "module": group,
                "hash": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        )
        try:
            tree = ast.parse(data, filename=relative)
        except SyntaxError as error:
            diagnostics.append(
                {
                    "severity": "error",
                    "message": error.msg or "синтаксическая ошибка",
                    "file": relative,
                    "line": error.lineno,
                }
            )
            continue
        except ValueError as error:  # например, неизвестная кодировка
            diagnostics.append(
                {
                    "severity": "error",
                    "message": str(error),
                    "file": relative,
                    "line": None,
                }
            )
            continue
        parsed.append((relative, module, group, tree))

    return file_entries, parsed, diagnostics


def _collect_symbols(parsed: list[tuple[str, str, str, ast.Module]]) -> list[_Sym]:
    symbols: list[_Sym] = []
    for relative, module, group, tree in parsed:
        symbols.append(
            _Sym(
                id=module,
                kind="module",
                name=module.rsplit(".", 1)[-1],
                node=tree,
                owner=None,
                class_id=None,
                module=module,
                group=group,
                signature=None,
                modifiers=None,
                file_path=relative,
            )
        )
        _collect(tree.body, module, module, group, None, None, relative, symbols, "module")
    return symbols


def _context_symbols(
    root: Path,
    roots: list[Path],
    symbols: Iterable[CodeSymbol],
    skip_files: set[str],
) -> list[_Sym]:
    result: list[_Sym] = []
    for symbol in symbols:
        if symbol.file_path in skip_files:
            continue
        module, group = _module_for_path(root, roots, symbol.file_path)
        result.append(
            _Sym(
                id=symbol.id,
                kind=symbol.kind,
                name=symbol.name,
                node=None,
                owner=symbol.owner_id,
                class_id=symbol.owner_id if symbol.kind == "method" else None,
                module=module,
                group=group,
                signature=symbol.signature,
                modifiers=symbol.modifiers,
                file_path=symbol.file_path,
            )
        )
    return result


def _module_for_path(root: Path, roots: list[Path], file_path: str) -> tuple[str, str]:
    path = Path(file_path)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    source_root = _containing_root(path, roots)
    if source_root is not None:
        inside = path.relative_to(source_root)
    elif _is_under(path, root):
        inside = path.relative_to(root)
    else:
        inside = Path(path.name)
    module = _module_name(inside)
    if not module:
        module = (source_root or root).name
    group = inside.parts[0] if len(inside.parts) > 1 else "root"
    return module, group


def _discover(roots: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    skip_fixtures = not include_fixtures()
    for base in roots:
        if not base.is_dir():
            continue
        base_inside_fixtures = FIXTURE_DIR in base.parts
        for current, directories, names in os.walk(base):
            directories[:] = sorted(
                name
                for name in directories
                if name not in SKIP_DIRS
                and not name.startswith(".")
                and not (
                    skip_fixtures
                    and not base_inside_fixtures
                    and name == FIXTURE_DIR
                )
            )
            for name in sorted(names):
                if name.endswith(".py"):
                    files.append(Path(current) / name)
    return sorted(set(files))


def _relative(root: Path, path: Path) -> str:
    try:
        value = str(path.relative_to(root))
    except ValueError:
        value = str(path)
    return value.replace("\\", "/") or "."


def _module_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_roots(root: Path, source_roots: list[str | Path] | None) -> list[Path]:
    if source_roots:
        roots = [Path(item).expanduser() for item in source_roots]
        roots = [item if item.is_absolute() else root / item for item in roots]
        existing = [item.resolve() for item in roots if item.is_dir()]
        if not existing:
            raise AdapterUnavailable(
                "каталоги исходников не найдены: "
                + ", ".join(str(item) for item in roots)
            )
        return existing

    conventional = root / "src"
    if conventional.is_dir() and next(conventional.rglob("*.py"), None) is not None:
        return [conventional.resolve()]
    return [root]


def _containing_root(path: Path, roots: list[Path]) -> Path | None:
    candidates = [item for item in roots if _is_under(path, item)]
    if not candidates:
        return None
    return max(candidates, key=lambda item: len(item.parts))


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _collect(
    body: list[ast.stmt],
    prefix: str,
    module: str,
    group: str,
    owner: str | None,
    class_id: str | None,
    file_path: str,
    out: list[_Sym],
    container: str,
) -> None:
    for node in body:
        if isinstance(node, ast.ClassDef):
            identifier = f"{prefix}.{node.name}"
            out.append(
                _Sym(
                    identifier,
                    "class",
                    node.name,
                    node,
                    owner,
                    class_id,
                    module,
                    group,
                    None,
                    _modifiers(node),
                    file_path,
                )
            )
            _collect(
                node.body,
                identifier,
                module,
                group,
                identifier,
                identifier,
                file_path,
                out,
                "class",
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            identifier = f"{prefix}.{node.name}"
            out.append(
                _Sym(
                    identifier,
                    "method" if container == "class" else "function",
                    node.name,
                    node,
                    owner,
                    class_id,
                    module,
                    group,
                    _signature(node),
                    _modifiers(node),
                    file_path,
                )
            )
            _collect(
                node.body,
                identifier,
                module,
                group,
                identifier,
                class_id,
                file_path,
                out,
                "function",
            )
        elif isinstance(node, ast.If):
            _collect(node.body, prefix, module, group, owner, class_id, file_path, out, container)
            _collect(node.orelse, prefix, module, group, owner, class_id, file_path, out, container)
        elif isinstance(node, ast.Try):
            _collect(node.body, prefix, module, group, owner, class_id, file_path, out, container)
            for handler in node.handlers:
                _collect(
                    handler.body,
                    prefix,
                    module,
                    group,
                    owner,
                    class_id,
                    file_path,
                    out,
                    container,
                )
            _collect(node.orelse, prefix, module, group, owner, class_id, file_path, out, container)
            _collect(
                node.finalbody,
                prefix,
                module,
                group,
                owner,
                class_id,
                file_path,
                out,
                container,
            )


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    parts: list[str] = []
    positional = list(args.posonlyargs) + list(args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults.extend(args.defaults)
    for argument, default in zip(positional, defaults):
        parts.append(argument.arg + ("=..." if default is not None else ""))
    if args.vararg:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for argument, default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(argument.arg + ("=..." if default is not None else ""))
    if args.kwarg:
        parts.append("**" + args.kwarg.arg)
    return f"{node.name}({', '.join(parts)})"


def _modifiers(node: ast.AST) -> str | None:
    values: list[str] = []
    if isinstance(node, ast.AsyncFunctionDef):
        values.append("async")
    for decorator in getattr(node, "decorator_list", []):
        try:
            values.append("@" + ast.unparse(decorator))
        except Exception:  # noqa: BLE001 — декоратор не должен ломать индексацию
            continue
    return " ".join(values) or None


def _start(node: ast.AST) -> int:
    return getattr(node, "lineno", 1)


def _end(node: ast.AST) -> int:
    if isinstance(node, ast.Module):
        last = max((getattr(item, "end_lineno", 1) or 1 for item in node.body), default=1)
        return max(last, 1)
    return getattr(node, "end_lineno", None) or getattr(node, "lineno", 1)


def _imports(
    tree: ast.Module,
    module: str,
    file_path: str,
) -> tuple[dict[str, str], list[CodeRelation]]:
    aliases: dict[str, str] = {}
    relations: list[CodeRelation] = []
    source = f"file:{file_path}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                aliases[local] = alias.name
                relations.append(
                    CodeRelation(source, alias.name, "import", file_path, node.lineno)
                )
        elif isinstance(node, ast.ImportFrom):
            base = _absolute_base(node, module, file_path)
            for alias in node.names:
                if alias.name == "*":
                    relations.append(
                        CodeRelation(source, base or "*", "import", file_path, node.lineno)
                    )
                    continue
                candidate = f"{base}.{alias.name}" if base else alias.name
                aliases[alias.asname or alias.name] = candidate
                relations.append(
                    CodeRelation(source, candidate, "import", file_path, node.lineno)
                )
    return aliases, relations


def _absolute_base(node: ast.ImportFrom, module: str, file_path: str) -> str:
    if not node.level:
        return node.module or ""

    if Path(file_path).name == "__init__.py":
        package = module
    else:
        package = module.rpartition(".")[0]

    parts = package.split(".") if package else []
    drop = node.level - 1
    if drop:
        parts = parts[:-drop] if drop <= len(parts) else []
    base = ".".join(part for part in parts if part)
    if node.module:
        base = f"{base}.{node.module}" if base else node.module
    return base


def _walk_calls(node: ast.AST) -> Iterator[ast.Call]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, ast.Call):
            yield child
        yield from _walk_calls(child)


def _walk_calls_in_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Call]:
    for statement in node.body:
        yield from _walk_calls(statement)
    for decorator in node.decorator_list:
        yield from _walk_calls(decorator)
    for default in list(node.args.defaults) + [
        item for item in node.args.kw_defaults if item is not None
    ]:
        yield from _walk_calls(default)


def _assigned_names(body: list[ast.stmt]) -> set[str]:
    names: set[str] = set()
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        stack.extend(ast.iter_child_nodes(node))
    return names


def _function_locals(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names = {argument.arg for argument in node.args.posonlyargs + node.args.args}
    names.update(argument.arg for argument in node.args.kwonlyargs)
    if node.args.vararg:
        names.add(node.args.vararg.arg)
    if node.args.kwarg:
        names.add(node.args.kwarg.arg)
    names.update(_assigned_names(node.body))
    return names


def _record(
    node: ast.Call,
    *,
    caller: _Sym,
    cls: str | None,
    local_names: set[str],
    aliases: dict[str, str],
    module: str,
    by_id: dict[str, _Sym],
    module_members: dict[str, dict[str, _Sym]],
    class_methods: dict[str, dict[str, _Sym]],
    namespace: _ProjectNamespace,
    file_path: str,
    calls: list[CallEdge],
) -> None:
    resolved = _resolve(
        node.func,
        cls=cls,
        local_names=local_names,
        aliases=aliases,
        module=module,
        by_id=by_id,
        module_members=module_members,
        class_methods=class_methods,
    )
    line = getattr(node, "lineno", 0)
    column = getattr(node, "col_offset", 0) + 1

    if resolved is None:
        external = _is_external_call(
            node.func,
            aliases=aliases,
            local_names=local_names,
            namespace=namespace,
        )
        calls.append(
            CallEdge(
                caller_id=caller.id,
                callee_id=None,
                callee_hint=_hint(node.func),
                resolution="external" if external else "unresolved",
                dispatch=None,
                file_path=file_path,
                line=line,
                column=column,
            )
        )
        return

    target, dispatch = resolved
    calls.append(
        CallEdge(
            caller_id=caller.id,
            callee_id=target.id,
            callee_hint=None,
            resolution="exact",
            dispatch=dispatch,
            file_path=file_path,
            line=line,
            column=column,
        )
    )


def _callee_tail(func: ast.expr, aliases: dict[str, str]) -> str:
    if isinstance(func, ast.Name):
        return aliases.get(func.id, func.id).rsplit(".", 1)[-1]
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _router_names(tree: ast.Module, aliases: dict[str, str]) -> set[str]:
    names: set[str] = set()
    for statement in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(statement, ast.Assign):
            targets = list(statement.targets)
            value = statement.value
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
            value = statement.value
        if not isinstance(value, ast.Call):
            continue
        if _callee_tail(value.func, aliases) not in _ROUTE_FACTORIES:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _route_methods(decorator: ast.Call) -> list[str]:
    for keyword in decorator.keywords:
        if keyword.arg != "methods" or not isinstance(
            keyword.value, (ast.List, ast.Tuple, ast.Set)
        ):
            continue
        values = [
            item.value.upper()
            for item in keyword.value.elts
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        ]
        if values:
            return values
    return ["GET"]


def _route_relations(symbol: _Sym, routers: set[str]) -> list[CodeRelation]:
    node = symbol.node
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not routers:
        return []
    result: list[CodeRelation] = []
    seen: set[str] = set()
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        func = decorator.func
        if not isinstance(func, ast.Attribute):
            continue
        if not isinstance(func.value, ast.Name) or func.value.id not in routers:
            continue
        attribute = func.attr.lower()
        if attribute not in _ROUTE_METHODS and attribute != "route":
            continue
        if not decorator.args:
            continue
        first = decorator.args[0]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            continue
        methods = (
            [attribute.upper()] if attribute != "route" else _route_methods(decorator)
        )
        for method in methods:
            target = f"route:{method} {first.value}"
            if target in seen:
                continue
            seen.add(target)
            result.append(
                CodeRelation(
                    symbol.id,
                    target,
                    "route",
                    symbol.file_path,
                    getattr(decorator, "lineno", 0) or 0,
                )
            )
    return result


def _leftmost_name(node: ast.expr) -> str | None:
    """Корень выражения: ``a.b.c()`` → ``a``, ``select(...).where()`` → ``select``."""
    while isinstance(node, ast.Attribute):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call):
        return _leftmost_name(node.func)
    return None


def _is_external_call(
    func: ast.expr,
    *,
    aliases: dict[str, str],
    local_names: set[str],
    namespace: _ProjectNamespace,
) -> bool:
    """Вызов заведомо внешнего кода.

    Внешним считается вызов, чей корень импортирован из пакета вне проекта
    или является builtin. Локальные имена и ``self`` остаются unresolved:
    по ним нельзя доказать, что цель вне проекта.
    """
    root = _leftmost_name(func)
    if root is None or root == "self" or root in local_names:
        return False
    target = aliases.get(root)
    if target:
        return not namespace.contains(target)
    return root in _EXTERNAL_BUILTINS


def _resolve(
    func: ast.expr,
    *,
    cls: str | None,
    local_names: set[str],
    aliases: dict[str, str],
    module: str,
    by_id: dict[str, _Sym],
    module_members: dict[str, dict[str, _Sym]],
    class_methods: dict[str, dict[str, _Sym]],
) -> tuple[_Sym, str] | None:
    if isinstance(func, ast.Name):
        if func.id in local_names:
            return None
        imported = _imported_symbol(func.id, aliases, by_id)
        if imported is not None:
            return imported, "direct" if imported.kind != "method" else "virtual"
        local = module_members.get(module, {}).get(func.id)
        if local is not None:
            return local, "direct"
        return None

    if isinstance(func, ast.Attribute):
        attribute = func.attr

        if isinstance(func.value, ast.Name) and func.value.id not in local_names:
            imported = by_id.get(aliases.get(func.value.id, ""))
            if imported is not None and imported.kind == "module":
                member = module_members.get(imported.id, {}).get(attribute)
                if member is not None:
                    return member, "direct"
            if imported is not None and imported.kind == "class":
                method = class_methods.get(imported.id, {}).get(attribute)
                if method is not None:
                    return method, "virtual"

        if isinstance(func.value, ast.Name) and func.value.id == "self" and cls:
            method = class_methods.get(cls, {}).get(attribute)
            if method is not None:
                return method, "virtual"

        if isinstance(func.value, ast.Call) and isinstance(func.value.func, ast.Name):
            name = func.value.func.id
            if name not in local_names:
                class_symbol = module_members.get(module, {}).get(name)
                if class_symbol is None:
                    imported = by_id.get(aliases.get(name, ""))
                    if imported is not None and imported.kind == "class":
                        class_symbol = imported
                if class_symbol is not None and class_symbol.kind == "class":
                    method = class_methods.get(class_symbol.id, {}).get(attribute)
                    if method is not None:
                        return method, "virtual"
    return None


def _resolve_base(
    node: ast.expr,
    *,
    module: str,
    aliases: dict[str, str],
    by_id: dict[str, _Sym],
    module_members: dict[str, dict[str, _Sym]],
) -> _Sym | None:
    """Разрешает базовый класс в символ графа.

    Поддерживаются ``Base``, ``pkg.Base``, ``pkg.mod.Base`` и generic-формы
    ``Base[T]``. Нерезолвимые базисы (внешние библиотеки) не создают ребро.
    """
    while isinstance(node, ast.Subscript):
        node = node.value

    if isinstance(node, ast.Name):
        imported = _imported_symbol(node.id, aliases, by_id)
        if imported is not None:
            return imported
        return module_members.get(module, {}).get(node.id)

    if not isinstance(node, ast.Attribute):
        return None

    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    parts.reverse()

    direct = by_id.get(".".join(parts))
    if direct is not None and direct.kind == "class":
        return direct

    head, rest = parts[0], parts[1:]
    owner = by_id.get(aliases.get(head, "")) or module_members.get(module, {}).get(head)
    if owner is None:
        return None
    if owner.kind == "module":
        target = by_id.get(".".join([owner.id, *rest]))
        if target is not None:
            return target
        if not rest:
            return None
        candidate = module_members.get(owner.id, {}).get(rest[0])
        if candidate is not None and len(rest) > 1:
            candidate = by_id.get(".".join([candidate.id, *rest[1:]]))
        return candidate
    if owner.kind == "class":
        return by_id.get(".".join([owner.id, *rest]))
    return None


def _imported_symbol(
    name: str,
    aliases: dict[str, str],
    by_id: dict[str, _Sym],
) -> _Sym | None:
    target = by_id.get(aliases.get(name, ""))
    if target is not None and target.kind != "module":
        return target
    return None


def _hint(node: ast.AST) -> str | None:
    try:
        value = ast.unparse(node)
    except Exception:  # noqa: BLE001 — подсказка не обязательна
        return None
    return value[:200]
