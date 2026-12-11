"""Java-адаптер: запускает JDK-индексатор и нормализует его вывод.

Решение использовать JDK Compiler API вместо Eclipse JDT зафиксировано в
docs/02-architecture.md (ADR-2). Контракт адаптера от этого не зависит:
JDT-адаптер сможет занять это место, отдавая тот же JSON.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

from .java_dependencies import (
    default_gradle_cache,
    default_maven_repository,
    resolve_external_dependencies,
)
from .models import CodeSymbol, IndexPayload
from .paths import FIXTURE_DIR, include_fixtures


class AdapterUnavailable(RuntimeError):
    """Адаптер нельзя запустить: нет инструмента или исходников."""


class JavaAdapter:
    language = "java"
    name = "jdk-compiler"
    source_suffixes = [".java"]
    supports_incremental = True

    def __init__(
        self,
        *,
        java_bin: str | None = None,
        javac_bin: str | None = None,
        cache_dir: str | Path | None = None,
        maven_repo: str | Path | None = None,
        gradle_cache: str | Path | None = None,
        android_sdk: str | Path | None = None,
        timeout_seconds: int = 600,
    ) -> None:
        self.java_bin = java_bin or shutil.which("java")
        self.javac_bin = javac_bin or shutil.which("javac")
        self.cache_dir = Path(cache_dir) if cache_dir else _default_cache_dir()
        self.maven_repo = (
            Path(maven_repo).expanduser()
            if maven_repo is not None
            else default_maven_repository()
        )
        self.gradle_cache = (
            Path(gradle_cache).expanduser()
            if gradle_cache is not None
            else default_gradle_cache()
        )
        self.android_sdk = (
            Path(android_sdk).expanduser() if android_sdk is not None else None
        )
        self.timeout_seconds = timeout_seconds

    # ── публичный API ───────────────────────────────────────────────────
    def index(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        root = Path(root).expanduser().resolve()
        if source_roots is None and not _discover_source_roots(root):
            return IndexPayload(
                language=self.language,
                adapter=self.name,
                root=str(root),
                files=[],
                symbols=[],
                calls=[],
                relations=[],
                diagnostics=[
                    {
                        "level": "info",
                        "message": "источники не найдены: каталоги fixtures исключены",
                    }
                ],
                note="источники не найдены (fixtures исключены)",
            )
        modules = _discover_modules(root, source_roots)
        watch_dirs = _watch_directories(root, modules)
        watch_names = list(_BUILD_WATCH_NAMES)
        if len(modules) <= 1:
            external, external_diagnostics = self._external_classpath(
                root, modules, classpath
            )
            payload = self._run(
                root,
                source_roots=source_roots,
                classpath=external if classpath is None else classpath,
                files=None,
            )
            payload = _append_diagnostics(payload, external_diagnostics)
            metadata_files = _metadata_file_entries(root, modules)
            payload = replace(
                payload,
                files=sorted(
                    [*payload.files, *metadata_files],
                    key=lambda item: str(item.get("path") or ""),
                ),
                watch_dirs=watch_dirs,
                watch_names=watch_names,
            )
            return payload
        return self._index_modules(root, modules, classpath)

    def _index_modules(
        self,
        root: Path,
        modules: list["_JavaModule"],
        classpath: list[str | Path] | None,
    ) -> IndexPayload:
        """Проиндексировать модули по отдельности и слить результат.

        Каждый модуль видит только свои source roots и source roots объявленных
        зависимостей (Maven/Gradle). Одинаковые FQN в независимых модулях
        получают модульный префикс в id, чтобы не перезаписывать друг друга.
        """
        external = _normalize(classpath, root)
        external_by_module: dict[str, list[Path]] = {
            module.id: list(external) for module in modules
        }
        diagnostics_by_module: dict[str, list[dict[str, object]]] = {
            module.id: [] for module in modules
        }
        if classpath is None:
            all_directories = [module.directory for module in modules]
            for module in modules:
                resolution = self._resolve_external(
                    root,
                    [module.directory],
                    internal_directories=all_directories,
                )
                external_by_module[module.id] = resolution.paths
                diagnostics_by_module[module.id] = resolution.diagnostics

        dependencies = _module_dependencies(root, modules)
        by_id = {module.id: module for module in modules}
        order, cyclic = _module_order(dependencies)
        payloads: list[IndexPayload] = []

        with tempfile.TemporaryDirectory(prefix="aiplat-java-modules-") as temporary:
            classes_root = Path(temporary)
            outputs: dict[str, Path] = {}
            for index, module_id in enumerate(order):
                module = by_id[module_id]
                needed = sorted(_dependency_closure(module_id, dependencies))
                module_external = [
                    path
                    for current in needed
                    for path in external_by_module.get(current, [])
                ]
                module_diagnostics = [
                    item
                    for current in needed
                    for item in diagnostics_by_module.get(current, [])
                ]
                if cyclic:
                    sourcepath = [
                        path
                        for current in needed
                        for path in by_id[current].source_roots
                    ]
                    module_classpath = list(module_external)
                    for current in needed:
                        module_classpath.extend(
                            _class_outputs(by_id[current].directory)
                        )
                else:
                    dependency_ids = [
                        current for current in needed if current != module_id
                    ]
                    sourcepath = list(module.source_roots)
                    module_classpath = list(module_external)
                    for current in dependency_ids:
                        output = outputs.get(current)
                        if output is not None and output.is_dir():
                            module_classpath.append(output)
                        else:
                            sourcepath.extend(by_id[current].source_roots)
                    module_classpath.extend(
                        _class_outputs(module.directory)
                    )

                safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", module_id) or "root"
                classes_out = classes_root / f"{index}-{safe_id}" / "classes"
                payload = self._run(
                    root,
                    source_roots=list(module.source_roots),
                    classpath=_dedupe_paths(module_classpath),
                    files=None,
                    sourcepath=sourcepath,
                    auto_classpath=False,
                    classes_out=classes_out,
                )
                payloads.append(_append_diagnostics(payload, module_diagnostics))
                outputs[module_id] = classes_out

        return _merge_module_payloads(
            root,
            modules,
            dependencies,
            payloads,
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
        """Проиндексировать только указанные файлы.

        Остальные source roots передаются javac как ``-sourcepath``, поэтому
        ссылки на неизменённые классы разрешаются. ``context`` не нужен:
        атрибуцию выполняет компилятор.
        """
        del context
        root = Path(root).expanduser().resolve()
        requested: list[Path] = []
        for item in files:
            path = Path(item).expanduser()
            if not path.is_absolute():
                path = root / path
            path = path.resolve()
            if not path.is_file():
                raise AdapterUnavailable(f"файл не найден: {path}")
            requested.append(path)
        if not requested:
            raise AdapterUnavailable("не переданы файлы для частичной индексации")

        roots = (
            _normalize(source_roots, root)
            if source_roots is not None
            else _discover_source_roots(root)
        )
        if len({_module_key(root, path) for path in roots}) > 1:
            raise AdapterUnavailable(
                "многомодульный Java-проект: частичная индексация пока не поддерживается"
            )

        return self._run(
            root,
            source_roots=source_roots,
            classpath=classpath,
            files=requested,
        )

    def _external_classpath(
        self,
        root: Path,
        modules: list["_JavaModule"],
        classpath: list[str | Path] | None,
    ) -> tuple[list[Path], list[dict[str, object]]]:
        if classpath is not None:
            return [], []
        resolution = self._resolve_external(
            root, [module.directory for module in modules]
        )
        return resolution.paths, resolution.diagnostics

    def _resolve_external(
        self,
        root: Path,
        directories: list[Path],
        *,
        internal_directories: list[Path] | None = None,
    ):
        return resolve_external_dependencies(
            root,
            directories,
            maven_repo=self.maven_repo,
            gradle_cache=self.gradle_cache,
            internal_directories=internal_directories,
            android_sdk=self.android_sdk,
        )

    def _run(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None,
        classpath: list[str | Path] | None,
        files: list[Path] | None,
        sourcepath: list[str | Path] | None = None,
        auto_classpath: bool = True,
        classes_out: str | Path | None = None,
    ) -> IndexPayload:
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise AdapterUnavailable(f"каталог проекта не найден: {root}")
        if not self.java_bin or not self.javac_bin:
            raise AdapterUnavailable("не найдены java/javac; требуется JDK 17+")

        roots = _normalize(source_roots, root)
        classpath_entries = _normalize(classpath, root)
        sourcepath_entries = _normalize(sourcepath, root)
        classes = self._ensure_compiled()

        with tempfile.TemporaryDirectory(prefix="aiplat-java-") as temporary:
            out_path = Path(temporary) / "index.json"
            command = [
                self.java_bin,
                "-cp",
                str(classes),
                "JavaIndexer",
                "--root",
                str(root),
                "--out",
                str(out_path),
            ]
            if roots:
                command += ["--source", os.pathsep.join(str(path) for path in roots)]
            if classpath_entries:
                command += [
                    "--classpath",
                    os.pathsep.join(str(path) for path in classpath_entries),
                ]
            if sourcepath_entries:
                command += [
                    "--sourcepath",
                    os.pathsep.join(str(path) for path in sourcepath_entries),
                ]
            if not auto_classpath:
                command += ["--no-auto-classpath"]
            if classes_out is not None:
                command += ["--classes-out", str(Path(classes_out).resolve())]
            if files:
                command += ["--files", os.pathsep.join(str(path) for path in files)]

            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise AdapterUnavailable(
                    f"индексатор не завершился за {self.timeout_seconds} с"
                ) from error

            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()[:2000]
                raise AdapterUnavailable(f"индексатор завершился с кодом {completed.returncode}: {detail}")
            if not out_path.is_file():
                raise AdapterUnavailable("индексатор не создал файл результата")

            payload = json.loads(out_path.read_text(encoding="utf-8"))

        result = IndexPayload.from_adapter_json(payload)
        if not result.source_suffixes:
            result = replace(result, source_suffixes=[".java"])
        return result

    def check(self) -> dict[str, object]:
        """Проверка готовности адаптера без запуска индексации."""
        return {
            "language": self.language,
            "adapter": self.name,
            "java": self.java_bin,
            "javac": self.javac_bin,
            "ready": bool(self.java_bin and self.javac_bin),
            "indexer_source": str(self._indexer_source()),
            "maven_repo": str(self.maven_repo),
            "gradle_cache": str(self.gradle_cache),
        }

    # ── внутренности ────────────────────────────────────────────────────
    def _indexer_source(self) -> Path:
        override = os.environ.get("AIPLAT_JAVA_INDEXER")
        if override:
            return Path(override).expanduser().resolve()

        candidates = [
            # установленный пакет: site-packages/aiplat/java/JavaIndexer.java
            Path(__file__).resolve().parents[1] / "java" / "JavaIndexer.java",
            # старые раскладки: <repo>/java и <repo>/src/java
            Path(__file__).resolve().parents[3] / "java" / "JavaIndexer.java",
            Path(__file__).resolve().parents[2] / "java" / "JavaIndexer.java",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        raise AdapterUnavailable("не найден JavaIndexer.java (задайте AIPLAT_JAVA_INDEXER)")

    def _ensure_compiled(self) -> Path:
        source = self._indexer_source()
        digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
        classes = self.cache_dir / f"indexer-{digest}" / "classes"
        marker = classes / "JavaIndexer.class"

        if marker.is_file():
            return classes

        classes.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [str(self.javac_bin), "-d", str(classes), str(source)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0 or not marker.is_file():
            detail = (completed.stderr or completed.stdout or "").strip()[:2000]
            raise AdapterUnavailable(f"не удалось собрать индексатор: {detail}")
        return classes


_HEAVY_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    ".gradle",
    ".idea",
    ".cache",
}
_BUILD_DIRS = {"target", "build", "out", "dist"}
_MAX_DISCOVERY_DEPTH = 9
_CLASS_OUTPUTS = (
    "target/classes",
    "target/test-classes",
    "build/classes/java/main",
    "build/classes/java/test",
)
_CLASS_KINDS = {"class", "interface", "enum", "record", "annotation"}
_BUILD_FILE_NAMES = ("pom.xml", "build.gradle", "build.gradle.kts")
_BUILD_WATCH_NAMES = (
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.lockfile",
    "libs.versions.toml",
)
_GRADLE_PROJECT = re.compile(
    r"project\s*\(\s*(?:path\s*:\s*)?['\"]:([^'\"]+)['\"]\s*\)"
)
_GRADLE_PROJECT_DIRS = (
    re.compile(
        r"project\s*\(\s*['\"]:([^'\"]+)['\"]\s*\)\s*\.projectDir\s*=\s*"
        r"new\s+File\s*\(\s*(?:settingsDir|rootDir)\s*,\s*['\"]([^'\"]+)['\"]\s*\)"
    ),
    re.compile(
        r"project\s*\(\s*['\"]:([^'\"]+)['\"]\s*\)\s*\.projectDir\s*=\s*"
        r"file\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    ),
    re.compile(
        r"project\s*\(\s*['\"]:([^'\"]+)['\"]\s*\)\s*\.projectDir\s*=\s*"
        r"new\s+File\s*\(\s*['\"]([^'\"]+)['\"]\s*\)"
    ),
)


@dataclass(frozen=True)
class _JavaModule:
    id: str
    directory: Path
    source_roots: tuple[Path, ...]


def _discover_source_roots(root: Path) -> list[Path]:
    root = Path(root).expanduser().resolve()
    roots: list[Path] = []
    for current, dirnames, _ in os.walk(root):
        current_path = Path(current)
        try:
            relative = current_path.relative_to(root)
        except ValueError:
            continue
        if len(relative.parts) > _MAX_DISCOVERY_DEPTH:
            dirnames[:] = []
            continue
        dirnames[:] = [
            name for name in dirnames if name not in _HEAVY_DIRS and name not in _BUILD_DIRS
        ]
        value = relative.as_posix()
        if value.endswith("src/main/java") or value.endswith("src/test/java"):
            roots.append(current_path.resolve())
            dirnames[:] = []
    if not roots:
        return [root]
    if include_fixtures() or FIXTURE_DIR in root.parts:
        return sorted(set(roots), key=lambda path: path.as_posix())

    filtered = [
        path
        for path in roots
        if FIXTURE_DIR not in path.relative_to(root).parts
    ]
    return sorted(set(filtered), key=lambda path: path.as_posix())


def _module_key(root: Path, source_root: str | Path) -> str:
    root = Path(root).expanduser().resolve()
    path = Path(source_root).expanduser().resolve()
    try:
        relative = path.relative_to(root)
    except ValueError:
        return path.as_posix()
    value = re.sub(
        r"(?:^|/)src/(?:main|test)/java$",
        "",
        relative.as_posix(),
    )
    return value if value not in ("", ".") else "root"


def _discover_modules(
    root: Path,
    source_roots: list[str | Path] | None,
) -> list["_JavaModule"]:
    root = Path(root).expanduser().resolve()
    if source_roots is None:
        roots = _discover_source_roots(root)
    else:
        roots = _normalize(source_roots, root) or [root]

    grouped: dict[str, list[Path]] = {}
    for path in roots:
        grouped.setdefault(_module_key(root, path), []).append(path)

    modules: list[_JavaModule] = []
    for module_id in sorted(grouped):
        directory = root if module_id == "root" else root / module_id
        modules.append(
            _JavaModule(
                id=module_id,
                directory=directory,
                source_roots=tuple(sorted(set(grouped[module_id]))),
            )
        )
    return modules


def _watch_directories(root: Path, modules: list[_JavaModule]) -> list[str]:
    """Каталоги, в которых новые build-файлы меняют classpath."""
    directories = {"."}
    for module in modules:
        try:
            relative = module.directory.resolve().relative_to(root)
        except ValueError:
            continue
        directories.add(relative.as_posix() or ".")
    if (root / "gradle").is_dir():
        directories.add("gradle")
    return sorted(directories)


def _has_build_file(module: _JavaModule) -> bool:
    return any(
        (module.directory / name).is_file()
        for name in _BUILD_FILE_NAMES
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _direct_child(element: ET.Element, name: str) -> ET.Element | None:
    for child in list(element):
        if _local_name(child.tag) == name:
            return child
    return None


def _child_text(element: ET.Element, name: str) -> str | None:
    child = _direct_child(element, name)
    if child is None or child.text is None:
        return None
    value = child.text.strip()
    return value or None


def _parse_pom(path: Path) -> tuple[str | None, list[str]]:
    try:
        project = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None, []
    artifact_id = _child_text(project, "artifactId")
    dependencies: list[str] = []
    dependencies_element = _direct_child(project, "dependencies")
    if dependencies_element is not None:
        for dependency in list(dependencies_element):
            if _local_name(dependency.tag) != "dependency":
                continue
            artifact = _child_text(dependency, "artifactId")
            if artifact and "${" not in artifact:
                dependencies.append(artifact)
    return artifact_id, dependencies


def _gradle_dependencies(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return _GRADLE_PROJECT.findall(text)


def _module_id_for_directory(root: Path, directory: Path) -> str:
    try:
        relative = directory.resolve().relative_to(root)
    except ValueError:
        return directory.resolve().as_posix()
    value = relative.as_posix()
    return value if value not in ("", ".") else "root"


def _gradle_project_mapping(root: Path, module_ids: set[str]) -> dict[str, str]:
    """Сопоставить Gradle project path с каталогом, если projectDir переопределён."""
    mapping: dict[str, str] = {}
    for name in ("settings.gradle", "settings.gradle.kts"):
        settings = root / name
        if not settings.is_file():
            continue
        try:
            text = settings.read_text(encoding="utf-8")
        except OSError:
            continue
        for pattern in _GRADLE_PROJECT_DIRS:
            for project_path, directory in pattern.findall(text):
                candidate = Path(directory)
                if not candidate.is_absolute():
                    candidate = root / candidate
                module_id = _module_id_for_directory(root, candidate)
                if module_id in module_ids:
                    mapping[project_path] = module_id
    return mapping


def _resolve_module_token(
    token: str,
    module_ids: set[str],
    artifact_modules: dict[str, set[str]],
    project_paths: dict[str, str] | None = None,
) -> str | None:
    normalized = token.lstrip(":").replace(":", "/")
    if project_paths and normalized in project_paths:
        return project_paths[normalized]
    if normalized in module_ids:
        return normalized
    if token in artifact_modules and len(artifact_modules[token]) == 1:
        return next(iter(artifact_modules[token]))
    if normalized in artifact_modules and len(artifact_modules[normalized]) == 1:
        return next(iter(artifact_modules[normalized]))
    matches = {
        module_id
        for module_id in module_ids
        if module_id.rsplit("/", 1)[-1] == normalized.rsplit("/", 1)[-1]
    }
    if len(matches) == 1:
        return next(iter(matches))
    return None


def _module_dependencies(
    root: Path,
    modules: list[_JavaModule],
) -> dict[str, set[str]]:
    module_ids = {module.id for module in modules}
    artifact_modules: dict[str, set[str]] = {}
    project_paths = _gradle_project_mapping(root, module_ids)
    pom_dependencies: dict[str, list[str]] = {}
    gradle_dependencies: dict[str, list[str]] = {}
    metadata: dict[str, bool] = {}

    for module in modules:
        metadata[module.id] = _has_build_file(module)
        pom = module.directory / "pom.xml"
        if pom.is_file():
            artifact_id, dependencies = _parse_pom(pom)
            pom_dependencies[module.id] = dependencies
            if artifact_id and "${" not in artifact_id:
                artifact_modules.setdefault(artifact_id, set()).add(module.id)
        for name in ("build.gradle", "build.gradle.kts"):
            build_file = module.directory / name
            if build_file.is_file():
                gradle_dependencies.setdefault(module.id, []).extend(
                    _gradle_dependencies(build_file)
                )

    has_metadata = any(metadata.values())
    dependencies: dict[str, set[str]] = {}
    for module in modules:
        declared: set[str] = set()
        for token in pom_dependencies.get(module.id, []):
            resolved = _resolve_module_token(token, module_ids, artifact_modules)
            if resolved:
                declared.add(resolved)
        for token in gradle_dependencies.get(module.id, []):
            resolved = _resolve_module_token(
                token, module_ids, artifact_modules, project_paths
            )
            if resolved:
                declared.add(resolved)
        declared.discard(module.id)

        if metadata[module.id]:
            dependencies[module.id] = declared
        elif has_metadata:
            # Модуль без build-файла: не теряем прежние межмодульные связи,
            # но модули с Maven/Gradle-метаданными остаются изолированными.
            dependencies[module.id] = module_ids - {module.id}
        else:
            dependencies[module.id] = module_ids - {module.id}
    return dependencies


def _dependency_closure(start: str, dependencies: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        module_id = stack.pop()
        if module_id in seen:
            continue
        seen.add(module_id)
        stack.extend(sorted(dependencies.get(module_id, set())))
    return seen


def _module_order(
    dependencies: dict[str, set[str]],
) -> tuple[list[str], set[str]]:
    order: list[str] = []
    state: dict[str, int] = {}
    cyclic: set[str] = set()

    def visit(module_id: str) -> None:
        state[module_id] = 1
        for dependency in sorted(dependencies.get(module_id, set())):
            if state.get(dependency, 0) == 1:
                cyclic.add(module_id)
                cyclic.add(dependency)
            elif state.get(dependency, 0) == 0:
                visit(dependency)
        state[module_id] = 2
        order.append(module_id)

    for module_id in sorted(dependencies):
        if state.get(module_id, 0) == 0:
            visit(module_id)
    return order, cyclic


def _class_outputs(directory: Path) -> list[Path]:
    result: list[Path] = []
    for relative in _CLASS_OUTPUTS:
        candidate = directory / relative
        if candidate.is_dir():
            result.append(candidate.resolve())
    return result


def _dedupe_paths(paths: list[str | Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for item in paths:
        path = Path(item)
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _metadata_file_entries(root: Path, modules: list[_JavaModule]) -> list[dict[str, object]]:
    """Файлы сборки, от которых зависит classpath модулей.

    Они попадают в code_files, чтобы правка pom.xml/build.gradle делала индекс
    устаревшим и запускала полную переиндексацию.
    """
    paths: dict[Path, str] = {}
    for module in modules:
        for name in (
            "pom.xml",
            "build.gradle",
            "build.gradle.kts",
            "gradle.lockfile",
        ):
            candidate = module.directory / name
            if candidate.is_file():
                paths[candidate.resolve()] = module.id
    for name in (
        "pom.xml",
        "settings.gradle",
        "settings.gradle.kts",
        "gradle.lockfile",
        "gradle/libs.versions.toml",
    ):
        candidate = root / name
        if candidate.is_file():
            paths.setdefault(candidate.resolve(), "root")

    entries: list[dict[str, object]] = []
    for path, module_id in sorted(paths.items(), key=lambda item: item[0].as_posix()):
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError:
            relative = path.as_posix()
        data = path.read_bytes()
        entries.append(
            {
                "path": relative,
                "module": module_id,
                "hash": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        )
    return entries


def _symbol_json(symbol: object) -> dict[str, object]:
    return {
        "id": symbol.id,  # type: ignore[attr-defined]
        "kind": symbol.kind,  # type: ignore[attr-defined]
        "name": symbol.name,  # type: ignore[attr-defined]
        "qualified_name": symbol.qualified_name,  # type: ignore[attr-defined]
        "owner_id": symbol.owner_id,  # type: ignore[attr-defined]
        "signature": symbol.signature,  # type: ignore[attr-defined]
        "file_path": symbol.file_path,  # type: ignore[attr-defined]
        "start_line": symbol.start_line,  # type: ignore[attr-defined]
        "end_line": symbol.end_line,  # type: ignore[attr-defined]
        "module": symbol.module,  # type: ignore[attr-defined]
        "modifiers": symbol.modifiers,  # type: ignore[attr-defined]
    }


def _call_json(call: object) -> dict[str, object]:
    return {
        "caller_id": call.caller_id,  # type: ignore[attr-defined]
        "callee_id": call.callee_id,  # type: ignore[attr-defined]
        "callee_hint": call.callee_hint,  # type: ignore[attr-defined]
        "resolution": call.resolution,  # type: ignore[attr-defined]
        "dispatch": call.dispatch,  # type: ignore[attr-defined]
        "file_path": call.file_path,  # type: ignore[attr-defined]
        "line": call.line,  # type: ignore[attr-defined]
        "column": call.column,  # type: ignore[attr-defined]
    }


def _relation_json(relation: object) -> dict[str, object]:
    return {
        "from_id": relation.from_id,  # type: ignore[attr-defined]
        "to_id": relation.to_id,  # type: ignore[attr-defined]
        "kind": relation.kind,  # type: ignore[attr-defined]
        "file_path": relation.file_path,  # type: ignore[attr-defined]
        "line": relation.line,  # type: ignore[attr-defined]
    }


def _qualify(identifier: str, module_id: str) -> str:
    if not identifier or identifier.startswith("file:") or ":" in identifier:
        return identifier
    return f"{module_id}:{identifier}"


def _merge_module_payloads(
    root: Path,
    modules: list[_JavaModule],
    dependencies: dict[str, set[str]],
    payloads: list[IndexPayload],
) -> IndexPayload:
    files: list[dict[str, object]] = []
    symbols: list[dict[str, object]] = []
    calls: list[dict[str, object]] = []
    relations: list[dict[str, object]] = []
    diagnostics: list[dict[str, object]] = []
    source_roots: set[str] = set()
    classpath: set[str] = set()

    for payload in payloads:
        files.extend(dict(item) for item in payload.files)
        symbols.extend(_symbol_json(symbol) for symbol in payload.symbols)
        calls.extend(_call_json(call) for call in payload.calls)
        relations.extend(_relation_json(relation) for relation in payload.relations)
        diagnostics.extend(dict(item) for item in payload.diagnostics)
        source_roots.update(payload.source_roots)
        classpath.update(
            entry
            for entry in payload.classpath
            if "aiplat-java-modules-" not in entry
        )

    files.extend(_metadata_file_entries(root, modules))
    file_modules = {
        str(item.get("path")): str(item.get("module") or "root")
        for item in files
        if item.get("path")
    }

    class_owner: dict[str, str | None] = {}
    for symbol in symbols:
        if symbol.get("kind") in _CLASS_KINDS:
            class_owner[str(symbol["id"])] = symbol.get("owner_id")  # type: ignore[arg-type]

    type_to_top: dict[str, str] = {}
    top_modules: dict[str, set[str]] = {}
    for symbol in symbols:
        if symbol.get("kind") not in _CLASS_KINDS:
            continue
        top = str(symbol["id"])
        visited: set[str] = set()
        while class_owner.get(top) and top not in visited:
            visited.add(top)
            top = str(class_owner[top])
        type_to_top[str(symbol["id"])] = top
        top_modules.setdefault(top, set()).add(
            str(symbol.get("module") or "root")
        )

    duplicate_tops = {
        top for top, module_ids in top_modules.items() if len(module_ids) > 1
    }
    modules_by_top = {
        top: module_ids for top, module_ids in top_modules.items()
    }

    def resolve_type(raw_type: str, current_module: str) -> str | None:
        top = type_to_top.get(raw_type)
        if top is None or top not in duplicate_tops:
            return raw_type
        candidates = modules_by_top[top]
        if current_module in candidates:
            return _qualify(raw_type, current_module)
        reachable = candidates & _dependency_closure(current_module, dependencies)
        if len(reachable) == 1:
            return _qualify(raw_type, next(iter(reachable)))
        if len(candidates) == 1:
            return _qualify(raw_type, next(iter(candidates)))
        return None

    def resolve_import(target: str, current_module: str) -> str:
        if target in type_to_top:
            return resolve_type(target, current_module) or target
        matches = [
            type_id
            for type_id in type_to_top
            if target.startswith(type_id + ".")
        ]
        if not matches:
            return target
        owner = max(matches, key=len)
        resolved = resolve_type(owner, current_module)
        if resolved is None:
            return target
        return resolved + target[len(owner):]

    for symbol in symbols:
        owner = symbol.get("owner_id")
        if symbol.get("kind") in _CLASS_KINDS:
            top = type_to_top.get(str(symbol["id"]))
        else:
            top = type_to_top.get(str(owner)) if owner else None
        if top not in duplicate_tops:
            continue
        module_id = str(symbol.get("module") or "root")
        new_id = _qualify(str(symbol["id"]), module_id)
        new_owner = _qualify(str(owner), module_id) if owner else None
        if symbol.get("kind") in _CLASS_KINDS:
            symbol["qualified_name"] = new_id
        elif new_owner:
            symbol["qualified_name"] = f"{new_owner}.{symbol.get('name')}"
        symbol["id"] = new_id
        symbol["owner_id"] = new_owner

    for call in calls:
        current_module = file_modules.get(str(call.get("file_path") or ""), "root")
        caller = call.get("caller_id")
        if caller:
            caller_owner = str(caller).split("#", 1)[0]
            top = type_to_top.get(caller_owner)
            if top in duplicate_tops:
                call["caller_id"] = _qualify(str(caller), current_module)

        callee = call.get("callee_id")
        if call.get("resolution") != "exact" or not callee:
            continue
        callee_owner = str(callee).split("#", 1)[0]
        resolved = resolve_type(callee_owner, current_module)
        if resolved is None:
            call["resolution"] = "unresolved"
            call["callee_hint"] = call.get("callee_hint") or callee
            call["callee_id"] = None
            call["dispatch"] = None
        elif resolved != callee_owner:
            call["callee_id"] = resolved + str(callee)[len(callee_owner):]

    for relation in relations:
        file_path = str(relation.get("file_path") or "")
        current_module = file_modules.get(file_path, "root")
        from_id = relation.get("from_id")
        if from_id and not str(from_id).startswith("file:"):
            from_owner = str(from_id).split("#", 1)[0]
            top = type_to_top.get(from_owner)
            if top in duplicate_tops:
                relation["from_id"] = _qualify(str(from_id), current_module)
        if relation.get("kind") in ("extends", "implements") and relation.get("to_id"):
            target = str(relation["to_id"])
            resolved = resolve_type(target, current_module)
            if resolved is not None:
                relation["to_id"] = resolved
        elif relation.get("kind") in ("import", "static_import") and relation.get("to_id"):
            relation["to_id"] = resolve_import(
                str(relation["to_id"]), current_module
            )

    unique_diagnostics: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for item in diagnostics:
        key = (
            str(item.get("severity") or ""),
            str(item.get("message") or ""),
            str(item.get("file") or ""),
            str(item.get("line") or ""),
        )
        unique_diagnostics.setdefault(key, item)
    diagnostics = list(unique_diagnostics.values())

    unique_symbols: dict[str, dict[str, object]] = {}
    for symbol in symbols:
        unique_symbols.setdefault(str(symbol["id"]), symbol)
    symbols = sorted(
        unique_symbols.values(),
        key=lambda item: (
            str(item.get("file_path") or ""),
            int(item.get("start_line") or 0),
            str(item.get("id") or ""),
        ),
    )
    files = sorted(files, key=lambda item: str(item.get("path") or ""))
    calls = sorted(
        calls,
        key=lambda item: (
            str(item.get("file_path") or ""),
            int(item.get("line") or 0),
            str(item.get("caller_id") or ""),
            str(item.get("callee_id") or ""),
        ),
    )
    relations = sorted(
        relations,
        key=lambda item: (
            str(item.get("file_path") or ""),
            int(item.get("line") or 0),
            str(item.get("from_id") or ""),
            str(item.get("to_id") or ""),
        ),
    )

    merged = {
        "schema_version": 1,
        "language": "java",
        "adapter": "jdk-compiler",
        "root": str(root),
        "source_roots": sorted(source_roots),
        "classpath": sorted(classpath),
        "files": files,
        "symbols": symbols,
        "calls": calls,
        "relations": relations,
        "diagnostics": diagnostics[:50],
        "watch_dirs": _watch_directories(root, modules),
        "watch_names": list(_BUILD_WATCH_NAMES),
        "note": f"многомодульная индексация: модулей — {len(modules)}",
    }
    result = IndexPayload.from_adapter_json(merged)
    return replace(result, source_suffixes=[".java"])


def _append_diagnostics(
    payload: IndexPayload,
    diagnostics: list[dict[str, object]],
) -> IndexPayload:
    if not diagnostics:
        return payload
    return replace(
        payload,
        diagnostics=[*payload.diagnostics, *diagnostics][:50],
    )


def _normalize(paths: list[str | Path] | None, root: Path) -> list[Path]:
    result: list[Path] = []
    for item in paths or []:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = root / path
        result.append(path.resolve())
    return result


def _default_cache_dir() -> Path:
    override = os.environ.get("AIPLAT_CACHE")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "aiplat" / "java-indexer"
