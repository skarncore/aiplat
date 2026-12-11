"""Офлайн-резолв внешних Java-зависимостей.

Резолвер не запускает Maven/Gradle и не ходит в сеть. Он читает build-файлы
проекта и ищет уже скачанные артефакты в локальных кэшах:
``~/.m2/repository`` и ``~/.gradle/caches/modules-2/files-2.1``.

Найденные jar добавляются в classpath модуля. Если артефакта нет, вызовы
остаются ``unresolved``, а в диагностику попадает предупреждение с координатой.
"""

from __future__ import annotations

import os
import re
import tomllib
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

_GRADLE_CONFIGS = (
    "implementation",
    "api",
    "compileOnly",
    "runtimeOnly",
    "compile",
    "runtime",
    "testImplementation",
    "testCompileOnly",
    "testRuntimeOnly",
    "annotationProcessor",
    "kapt",
)
_GRADLE_DEPENDENCY = re.compile(
    r"(?m)^\s*(?P<config>" + "|".join(_GRADLE_CONFIGS) + r")\s*(?:\(|\s)\s*"
    r"(?P<value>.+?)\s*\)?\s*\}?\s*$"
)
_GRADLE_VARIABLE = re.compile(
    r"(?m)^\s*(?:(?:def|val|var)\s+|(?:rootProject\.)?ext\.)?"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*['\"]([^'\"]+)['\"]"
)
_GRADLE_COORDINATE = re.compile(
    r"['\"]([A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+:[^'\"]+)['\"]"
)


@dataclass(frozen=True)
class Dependency:
    group: str
    artifact: str
    version: str
    classifier: str | None = None
    scope: str | None = None
    optional: bool = False

    @property
    def coordinate(self) -> str:
        suffix = f":{self.classifier}" if self.classifier else ""
        return f"{self.group}:{self.artifact}:{self.version}{suffix}"


@dataclass
class ExternalResolution:
    paths: list[Path] = field(default_factory=list)
    diagnostics: list[dict[str, object]] = field(default_factory=list)


def default_maven_repository() -> Path:
    """Локальный Maven-репозиторий без запуска Maven."""
    override = os.environ.get("AIPLAT_MAVEN_REPO")
    if override:
        return Path(override).expanduser()

    settings = Path.home() / ".m2" / "settings.xml"
    try:
        text = settings.read_text(encoding="utf-8")
    except OSError:
        text = ""
    match = re.search(r"<localRepository>\s*([^<]+?)\s*</localRepository>", text)
    if match:
        return Path(match.group(1)).expanduser()
    return Path.home() / ".m2" / "repository"


def default_gradle_cache() -> Path:
    """Каталог Gradle module cache (files-2.1), а не весь ``~/.gradle``."""
    override = os.environ.get("AIPLAT_GRADLE_CACHE")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"


def default_android_sdk() -> Path | None:
    """Локальный Android SDK без запуска Gradle.

    Порядок: явный override, стандартные переменные, типовые установки.
    Возвращается только каталог, в котором есть ``platforms``.
    """
    override = os.environ.get("AIPLAT_ANDROID_HOME") or os.environ.get(
        "AIPLAT_ANDROID_SDK"
    )
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override).expanduser())
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(name)
        if value:
            candidates.append(Path(value).expanduser())
    candidates.extend(
        [
            Path.home() / "Library" / "Android" / "sdk",
            Path.home() / "Android" / "Sdk",
            Path("/usr/local/share/android-sdk"),
        ]
    )
    for candidate in candidates:
        try:
            if (candidate / "platforms").is_dir():
                return candidate.resolve()
        except OSError:
            continue
    return None


def android_platform_jar(sdk: str | Path) -> Path | None:
    """Самый новый ``platforms/android-XX/android.jar`` в SDK."""
    platforms = Path(sdk).expanduser() / "platforms"
    try:
        directories = [item for item in platforms.iterdir() if item.is_dir()]
    except OSError:
        return None

    def version_key(path: Path) -> tuple[int, ...]:
        numbers = re.findall(r"\d+", path.name)
        return tuple(int(item) for item in numbers) or (0,)

    for platform in sorted(directories, key=version_key, reverse=True):
        jar = platform / "android.jar"
        if jar.is_file():
            return jar
    return None


_ANDROID_SKIP = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "target",
    "build",
    "out",
    "dist",
    ".gradle",
    ".idea",
    ".cache",
    "__pycache__",
}


def _looks_android(directories: list[Path]) -> bool:
    """Проект действительно Android: манифест или Android Gradle plugin.

    Модуль может лежать не в корне (например, ``android/app``), поэтому
    маркеры ищутся на ограниченную глубину с пропуском артефактов сборки.
    """
    for directory in directories:
        base_depth = len(directory.parts)
        for current, dirs, files in os.walk(directory):
            current_path = Path(current)
            depth = len(current_path.parts) - base_depth
            if depth >= 4:
                dirs[:] = []
            else:
                dirs[:] = [item for item in dirs if item not in _ANDROID_SKIP]
            if "AndroidManifest.xml" in files:
                return True
            for name in ("build.gradle", "build.gradle.kts"):
                if name not in files:
                    continue
                try:
                    text = (current_path / name).read_text(
                        encoding="utf-8", errors="ignore"
                    )
                except OSError:
                    continue
                if "com.android." in text or "android {" in text:
                    return True
    return False


def resolve_external_dependencies(
    root: str | Path,
    module_directories: list[str | Path],
    *,
    maven_repo: str | Path | None = None,
    gradle_cache: str | Path | None = None,
    internal_directories: list[str | Path] | None = None,
    android_sdk: str | Path | None = None,
) -> ExternalResolution:
    """Собрать внешний classpath из локальных кэшей.

    ``module_directories`` — каталоги найденных модулей. Корень добавляется
    автоматически, потому что Maven parent/aggregator и Gradle root-проект
    могут объявлять зависимости для дочерних модулей.
    """
    root_path = Path(root).expanduser().resolve()
    directories: list[Path] = []
    for item in [root_path, *module_directories]:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = root_path / path
        path = path.resolve()
        if path.is_dir() and path not in directories:
            directories.append(path)

    maven_repository = (
        Path(maven_repo).expanduser()
        if maven_repo is not None
        else default_maven_repository()
    )
    modules_cache = (
        Path(gradle_cache).expanduser()
        if gradle_cache is not None
        else default_gradle_cache()
    )

    poms = [directory / "pom.xml" for directory in directories]
    internal = _dedupe_directories(
        root_path,
        internal_directories if internal_directories is not None else directories,
    )
    internal_poms = [directory / "pom.xml" for directory in internal]
    maven = _resolve_maven(poms, maven_repository, internal_poms)

    catalog_path = root_path / "gradle" / "libs.versions.toml"
    catalog = _parse_version_catalog(catalog_path)
    build_files = _discover_build_scripts(
        directories, ("build.gradle", "build.gradle.kts")
    )
    lock_files = _discover_build_scripts(directories, ("gradle.lockfile",))
    gradle = _resolve_gradle(build_files, lock_files, modules_cache, catalog)

    paths: list[Path] = []
    diagnostics: list[dict[str, object]] = []
    seen_paths: set[str] = set()
    seen_diagnostics: set[tuple[str, str]] = set()

    android = ExternalResolution()
    if _looks_android(directories):
        sdk = (
            Path(android_sdk).expanduser()
            if android_sdk is not None
            else default_android_sdk()
        )
        if sdk is None:
            android.diagnostics.append(
                _warning(
                    "Android SDK не найден: задайте ANDROID_HOME или AIPLAT_ANDROID_HOME"
                )
            )
        else:
            jar = android_platform_jar(sdk)
            if jar is None:
                android.diagnostics.append(
                    _warning(f"Android SDK найден, но android.jar отсутствует: {sdk}")
                )
            else:
                android.paths.append(jar)

    for item in [*android.paths, *maven.paths, *gradle.paths]:
        key = str(item)
        if key not in seen_paths:
            seen_paths.add(key)
            paths.append(item)
    for item in [*android.diagnostics, *maven.diagnostics, *gradle.diagnostics]:
        key = (str(item.get("severity")), str(item.get("message")))
        if key not in seen_diagnostics:
            seen_diagnostics.add(key)
            diagnostics.append(item)
    return ExternalResolution(paths=paths, diagnostics=diagnostics)


def _resolve_maven(
    poms: list[Path],
    repository: Path,
    internal_poms: list[Path] | None = None,
) -> ExternalResolution:
    internal: set[tuple[str, str]] = set()
    for pom in internal_poms or []:
        if not pom.is_file():
            continue
        _dependencies, _problems, (group, artifact) = _parse_pom_dependencies(pom)
        if group and artifact:
            internal.add((group, artifact))

    parsed: list[
        tuple[Path, list[Dependency], list[str], tuple[str | None, str | None]]
    ] = []
    for pom in poms:
        if not pom.is_file():
            continue
        dependencies, problems, project = _parse_pom_dependencies(pom)
        parsed.append((pom, dependencies, problems, project))

    paths: list[Path] = []
    diagnostics: list[dict[str, object]] = []
    seen: set[str] = set()
    for pom, dependencies, problems, _project in parsed:
        for problem in problems:
            diagnostics.append(_warning(f"Maven ({pom.name}): {problem}"))
        for dependency in dependencies:
            if (dependency.group, dependency.artifact) in internal:
                # Внутрипроектная зависимость компилируется адаптером отдельно,
                # а не ищется в локальном Maven-репозитории.
                continue
            path = _maven_jar_path(repository, dependency)
            if path is not None and path.is_file():
                if str(path) not in seen:
                    seen.add(str(path))
                    paths.append(path)
            else:
                expected = path if path is not None else repository
                diagnostics.append(
                    _warning(
                        "Maven-зависимость не найдена локально: "
                        f"{dependency.coordinate} (ожидался {expected})"
                    )
                )
    return ExternalResolution(paths=paths, diagnostics=diagnostics)


def _parse_pom_dependencies(
    pom: Path,
) -> tuple[list[Dependency], list[str], tuple[str | None, str | None]]:
    try:
        project = ET.parse(pom).getroot()
    except (ET.ParseError, OSError) as error:
        return [], [f"не удалось разобрать pom.xml: {error}"], (None, None)

    properties, group, artifact = _pom_properties(project)
    management: dict[tuple[str, str], str] = {}
    managed = _direct_child(project, "dependencyManagement")
    managed_dependencies = (
        _direct_child(managed, "dependencies") if managed is not None else None
    )
    if managed_dependencies is not None:
        for element in list(managed_dependencies):
            if _local_name(element.tag) != "dependency":
                continue
            item, _problem = _dependency_from_element(element, properties)
            if item is not None:
                management[(item.group, item.artifact)] = item.version

    dependencies: list[Dependency] = []
    problems: list[str] = []
    dependencies_element = _direct_child(project, "dependencies")
    if dependencies_element is not None:
        for element in list(dependencies_element):
            if _local_name(element.tag) != "dependency":
                continue
            item, problem = _dependency_from_element(
                element, properties, management
            )
            if problem:
                problems.append(problem)
            if item is not None:
                dependencies.append(item)
    return dependencies, problems, (group, artifact)


def _pom_properties(project: ET.Element) -> tuple[dict[str, str], str | None, str | None]:
    properties: dict[str, str] = {}
    values = _direct_child(project, "properties")
    if values is not None:
        for element in list(values):
            if element.text and element.text.strip():
                properties[_local_name(element.tag)] = element.text.strip()

    parent = _direct_child(project, "parent")
    parent_group = _child_text(parent, "groupId") if parent is not None else None
    parent_version = _child_text(parent, "version") if parent is not None else None
    group = _child_text(project, "groupId") or parent_group
    artifact = _child_text(project, "artifactId")
    version = _child_text(project, "version") or parent_version
    if group:
        properties["project.groupId"] = group
        properties["pom.groupId"] = group
    if artifact:
        properties["project.artifactId"] = artifact
        properties["pom.artifactId"] = artifact
    if version:
        properties["project.version"] = version
        properties["pom.version"] = version
    if parent_version:
        properties["project.parent.version"] = parent_version
        properties["parent.version"] = parent_version
    return properties, group, artifact


def _dependency_from_element(
    element: ET.Element,
    properties: dict[str, str],
    management: dict[tuple[str, str], str] | None = None,
) -> tuple[Dependency | None, str | None]:
    group = _resolve_value(_child_text(element, "groupId"), properties)
    artifact = _resolve_value(_child_text(element, "artifactId"), properties)
    version = _resolve_value(_child_text(element, "version"), properties)
    classifier = _resolve_value(_child_text(element, "classifier"), properties)
    scope = _resolve_value(_child_text(element, "scope"), properties)
    optional = (
        _resolve_value(_child_text(element, "optional"), properties) or ""
    ).lower() == "true"
    kind = (_resolve_value(_child_text(element, "type"), properties) or "jar").lower()

    if not group or not artifact:
        return None, "у зависимости нет groupId/artifactId"
    if not version and management is not None:
        version = management.get((group, artifact))
    if kind == "pom":
        return None, None
    if not version:
        return None, f"у зависимости {group}:{artifact} не указана версия"
    if "${" in version or "${" in group or "${" in artifact:
        return None, f"не разрешены свойства зависимости {group}:{artifact}:{version}"
    return (
        Dependency(
            group=group,
            artifact=artifact,
            version=version,
            classifier=classifier,
            scope=scope,
            optional=optional,
        ),
        None,
    )


def _maven_jar_path(repository: Path, dependency: Dependency) -> Path | None:
    group_path = Path(*dependency.group.split("."))
    classifier = f"-{dependency.classifier}" if dependency.classifier else ""
    filename = f"{dependency.artifact}-{dependency.version}{classifier}.jar"
    return (
        repository
        / group_path
        / dependency.artifact
        / dependency.version
        / filename
    )


def _discover_build_scripts(
    directories: list[Path],
    names: tuple[str, ...],
    *,
    max_depth: int = 3,
) -> list[Path]:
    """Build-файлы модулей, включая вложенные (например, ``android/app``)."""
    result: list[Path] = []
    seen: set[str] = set()
    for directory in directories:
        base_depth = len(directory.parts)
        for current, dirs, files in os.walk(directory):
            current_path = Path(current)
            depth = len(current_path.parts) - base_depth
            if depth >= max_depth:
                dirs[:] = []
            else:
                dirs[:] = [item for item in dirs if item not in _ANDROID_SKIP]
            for name in names:
                if name not in files:
                    continue
                candidate = (current_path / name).resolve()
                key = str(candidate)
                if key not in seen:
                    seen.add(key)
                    result.append(candidate)
    return sorted(result)


_TRANSITIVE_SKIP_SCOPES = {"test", "provided", "system", "import"}


def _gradle_pom_path(cache: Path, dependency: Dependency) -> Path | None:
    base = cache / dependency.group / dependency.artifact / dependency.version
    if not base.is_dir():
        return None
    expected = f"{dependency.artifact}-{dependency.version}.pom"
    candidates = sorted(path for path in base.rglob("*.pom") if path.name == expected)
    return candidates[0] if candidates else None


def _gradle_dependency_closure(
    cache: Path,
    direct: list[Dependency],
    *,
    max_depth: int = 8,
    max_nodes: int = 400,
) -> tuple[list[tuple[Dependency, int]], list[dict[str, object]]]:
    """Транзитивное замыкание по POM из Gradle-кэша.

    Учитываются compile/runtime-зависимости; test/provided/system и optional
    пропускаются. Ключ — ``group:artifact``: прямой выбор важнее транзитивного,
    одинаковые координаты не дублируются, циклы не разворачиваются.
    """
    queue: deque[tuple[Dependency, int]] = deque((item, 0) for item in direct)
    seen: set[tuple[str, str]] = set()
    result: list[tuple[Dependency, int]] = []
    diagnostics: list[dict[str, object]] = []

    while queue and len(result) < max_nodes:
        dependency, depth = queue.popleft()
        key = (dependency.group, dependency.artifact)
        if key in seen:
            continue
        seen.add(key)
        result.append((dependency, depth))

        pom = _gradle_pom_path(cache, dependency)
        if pom is None or depth >= max_depth:
            continue
        dependencies, problems, _project = _parse_pom_dependencies(pom)
        if depth == 0:
            for problem in problems[:2]:
                diagnostics.append(_warning(f"Gradle POM ({pom.name}): {problem}"))
        for item in dependencies:
            if item.optional:
                continue
            if (item.scope or "").lower() in _TRANSITIVE_SKIP_SCOPES:
                continue
            queue.append((item, depth + 1))

    if queue:
        diagnostics.append(
            _warning(
                "Gradle: транзитивное замыкание обрезано "
                f"({len(result)} зависимостей)"
            )
        )
    return result, diagnostics


def _resolve_gradle(
    build_files: list[Path],
    lock_files: list[Path],
    cache: Path,
    catalog: dict[str, str],
) -> ExternalResolution:
    dependencies: list[Dependency] = []
    diagnostics: list[dict[str, object]] = []
    for build_file in build_files:
        if not build_file.is_file():
            continue
        items, problems = _parse_gradle_dependencies(build_file, catalog)
        dependencies.extend(items)
        for problem in problems:
            diagnostics.append(_warning(f"Gradle ({build_file.name}): {problem}"))

    for lock_file in lock_files:
        if not lock_file.is_file():
            continue
        try:
            lines = lock_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            text = line.split("#", 1)[0].strip()
            if not text or "=" not in text:
                continue
            coordinate, _configuration = text.split("=", 1)
            item, problem = _parse_coordinate(coordinate, "lockfile")
            if item is not None:
                dependencies.append(item)
            elif problem and ":" in coordinate:
                diagnostics.append(_warning(f"Gradle ({lock_file.name}): {problem}"))

    closure, transitive_diagnostics = _gradle_dependency_closure(
        cache, dependencies
    )
    diagnostics.extend(transitive_diagnostics)

    paths: list[Path] = []
    seen: set[str] = set()
    for dependency, depth in closure:
        found = _gradle_artifact_paths(cache, dependency)
        if found:
            for path in found:
                if path.is_file() and str(path) not in seen:
                    seen.add(str(path))
                    paths.append(path)
            continue
        expected = _gradle_jar_path(cache, dependency) or cache
        if _gradle_aar_exists(cache, dependency):
            diagnostics.append(
                _warning(
                    "Gradle-зависимость найдена как AAR, но classes.jar не "
                    f"извлечён: {dependency.coordinate} (нужен хотя бы один build)"
                )
            )
            continue
        if depth == 0:
            diagnostics.append(
                _warning(
                    "Gradle-зависимость не найдена локально: "
                    f"{dependency.coordinate} (ожидался {expected})"
                )
            )
        else:
            diagnostics.append(
                _warning(
                    "Gradle-транзитивная зависимость не найдена локально: "
                    f"{dependency.coordinate}"
                )
            )
    return ExternalResolution(paths=paths, diagnostics=diagnostics)


def _parse_gradle_dependencies(
    build_file: Path,
    catalog: dict[str, str],
) -> tuple[list[Dependency], list[str]]:
    try:
        text = build_file.read_text(encoding="utf-8")
    except OSError as error:
        return [], [f"не удалось прочитать build-файл: {error}"]

    # Разбор не зависит от переносов строк: ``dependencies { implementation ... }``
    # и несколько объявлений через ``;`` тоже должны находиться.
    scan = re.sub(r"\{[ \t]*(?=\S)", "{\n", text)
    scan = scan.replace(";", "\n")
    variables = {
        name: value for name, value in _GRADLE_VARIABLE.findall(scan)
    }
    dependencies: list[Dependency] = []
    problems: list[str] = []
    for match in _GRADLE_DEPENDENCY.finditer(scan):
        value = match.group("value").strip()
        if value.startswith(("project(", "files(", "fileTree(")):
            continue
        item, problem = _gradle_dependency(value, variables, catalog)
        if problem:
            problems.append(problem)
        if item is not None:
            dependencies.append(item)
    return dependencies, problems


def _gradle_dependency(
    value: str,
    variables: dict[str, str],
    catalog: dict[str, str],
) -> tuple[Dependency | None, str | None]:
    value = value.strip().strip("'\"")
    if value.startswith("libs."):
        alias = value[5:]
        coordinate = catalog.get(alias) or catalog.get(alias.replace("-", "."))
        if coordinate is None:
            return None, f"не найдена версия в version catalog: {value}"
        value = coordinate
    else:
        match = _GRADLE_COORDINATE.search(value)
        if match:
            value = match.group(1)

    value = _resolve_gradle_variables(value, variables)
    if "$" in value or "${" in value:
        return None, f"не разрешена версия Gradle-зависимости: {value}"
    return _parse_coordinate(value, "gradle")


def _resolve_gradle_variables(value: str, variables: dict[str, str]) -> str:
    for _ in range(10):
        replaced = re.sub(
            r"\$\{([^}]+)\}",
            lambda match: variables.get(match.group(1).strip(), match.group(0)),
            value,
        )
        replaced = re.sub(
            r"\$([A-Za-z_][A-Za-z0-9_]*)",
            lambda match: variables.get(match.group(1), match.group(0)),
            replaced,
        )
        if replaced == value:
            break
        value = replaced
    return value


def _parse_coordinate(
    value: str,
    scope: str | None = None,
) -> tuple[Dependency | None, str | None]:
    text = value.strip().strip("'\"")
    if not text or text.startswith("project("):
        return None, None
    if "@" in text:
        text = text.split("@", 1)[0]
    parts = text.split(":")
    if len(parts) not in (3, 4):
        return None, None
    group, artifact, version = parts[:3]
    if not group or not artifact or not version:
        return None, f"неполная координата зависимости: {value}"
    if "$" in text or "${" in text:
        return None, f"не разрешена версия зависимости: {value}"
    return (
        Dependency(
            group=group,
            artifact=artifact,
            version=version,
            classifier=parts[3] if len(parts) == 4 and parts[3] else None,
            scope=scope,
        ),
        None,
    )


def _gradle_jar_path(cache: Path, dependency: Dependency) -> Path | None:
    base = cache / dependency.group / dependency.artifact / dependency.version
    if not base.is_dir():
        return None
    classifier = f"-{dependency.classifier}" if dependency.classifier else ""
    expected = f"{dependency.artifact}-{dependency.version}{classifier}.jar"
    candidates = sorted(
        path
        for path in base.rglob("*.jar")
        if "-sources" not in path.name and "-javadoc" not in path.name
    )
    for candidate in candidates:
        if candidate.name == expected:
            return candidate
    return None


def _gradle_aar_exists(cache: Path, dependency: Dependency) -> bool:
    base = cache / dependency.group / dependency.artifact / dependency.version
    if not base.is_dir():
        return False
    return any(base.rglob("*.aar"))


def _gradle_artifact_candidates(dependency: Dependency) -> list[Dependency]:
    """Основная координата и KMP-вариант ``-jvm`` (например, annotation-jvm)."""
    result = [dependency]
    if dependency.classifier is None and not dependency.artifact.endswith("-jvm"):
        result.append(
            Dependency(
                group=dependency.group,
                artifact=f"{dependency.artifact}-jvm",
                version=dependency.version,
                scope=dependency.scope,
                optional=dependency.optional,
            )
        )
    return result


def _gradle_artifact_paths(cache: Path, dependency: Dependency) -> list[Path]:
    """Jar из кэша или classes.jar, извлечённый Gradle из AAR.

    Android-библиотеки распространяются как ``.aar``; javac читает только
    ``classes.jar``. Gradle кладёт его в ``caches/<ver>/transforms/...``.
    Для Kotlin Multiplatform проверяется вариант ``<artifact>-jvm``.
    """
    for candidate in _gradle_artifact_candidates(dependency):
        jar = _gradle_jar_path(cache, candidate)
        if jar is not None:
            return [jar]
        if not _gradle_aar_exists(cache, candidate):
            continue
        classes = _transformed_classes_jar(cache, candidate)
        if classes is not None:
            return [classes]
    return []


def _transformed_classes_jar(cache: Path, dependency: Dependency) -> Path | None:
    caches_root = cache.parent.parent
    if not caches_root.is_dir():
        return None
    name = f"{dependency.artifact}-{dependency.version}"
    patterns = (
        f"*/transforms/*/transformed/{name}/jars/classes.jar",
        f"transforms-*/*/{name}/jars/classes.jar",
        f"transforms-*/*/*/{name}/jars/classes.jar",
    )
    for pattern in patterns:
        try:
            candidates = sorted(caches_root.glob(pattern))
        except OSError:
            continue
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def _parse_version_catalog(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    versions = {
        str(name): str(value)
        for name, value in (data.get("versions") or {}).items()
        if isinstance(value, str)
    }
    result: dict[str, str] = {}
    for alias, item in (data.get("libraries") or {}).items():
        coordinate: str | None = None
        if isinstance(item, str):
            coordinate = item
        elif isinstance(item, dict):
            module = item.get("module")
            version = item.get("version")
            if isinstance(version, dict) and version.get("ref"):
                version = versions.get(str(version["ref"]))
            if module and version:
                coordinate = f"{module}:{version}"
            elif item.get("group") and item.get("name") and version:
                coordinate = f"{item['group']}:{item['name']}:{version}"
        if not coordinate:
            continue
        result[str(alias)] = coordinate
        result[str(alias).replace("-", ".")] = coordinate
    return result


def _dedupe_directories(root: Path, values: list[str | Path]) -> list[Path]:
    result: list[Path] = []
    for item in values:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if path.is_dir() and path not in result:
            result.append(path)
    return result


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _direct_child(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    for child in list(element):
        if _local_name(child.tag) == name:
            return child
    return None


def _child_text(element: ET.Element | None, name: str) -> str | None:
    child = _direct_child(element, name)
    if child is None or child.text is None:
        return None
    value = child.text.strip()
    return value or None


def _resolve_value(value: str | None, properties: dict[str, str]) -> str | None:
    if not value:
        return value
    for _ in range(10):
        replaced = re.sub(
            r"\$\{([^}]+)\}",
            lambda match: properties.get(match.group(1).strip(), match.group(0)),
            value,
        )
        if replaced == value:
            break
        value = replaced
    return value


def _warning(message: str) -> dict[str, object]:
    return {
        "severity": "warning",
        "message": message,
        "file": None,
        "line": None,
    }
