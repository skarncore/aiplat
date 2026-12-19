"""Реестр языковых адаптеров и автоопределение языка проекта.

Ядро не знает про конкретные языки: адаптер выбирается по имени, а результат
обязан соответствовать общему JSON-контракту (см. docs/02-architecture.md).
"""

from __future__ import annotations

import os
from pathlib import Path

from .cpp import CppAdapter
from .cpp import SUFFIXES as CPP_SUFFIXES
from .java import AdapterUnavailable, JavaAdapter
from .kotlin import KotlinAdapter
from .paths import FIXTURE_DIR, include_fixtures
from .python import PythonAdapter
from .typescript import TypeScriptAdapter

ADAPTERS = {
    "cpp": CppAdapter,
    "java": JavaAdapter,
    "kotlin": KotlinAdapter,
    "python": PythonAdapter,
    "typescript": TypeScriptAdapter,
}

JAVA_MARKERS = (
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
)
KOTLIN_MARKERS = ("build.gradle.kts", "settings.gradle.kts")
CPP_MARKERS = (
    "CMakeLists.txt",
    "Makefile",
    "makefile",
    "meson.build",
    "compile_commands.json",
)
PYTHON_MARKERS = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "Pipfile",
    "poetry.lock",
)

# Каталоги, в которых нет исходников проекта; обход в них дорог и бесполезен.
SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "build",
    "target",
    "out",
    "dist",
    "__pycache__",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".gradle",
    ".next",
    ".nuxt",
    ".turbo",
    ".svelte-kit",
    "coverage",
}


def build_adapter(language: str):
    if language == "polyglot":
        from .multi import MultiAdapter

        return MultiAdapter()
    factory = ADAPTERS.get(language)
    if factory is None:
        available = ", ".join(sorted([*ADAPTERS, "polyglot"]))
        raise AdapterUnavailable(
            f"нет адаптера для языка: {language} (доступны: {available})"
        )
    return factory()


def detect_language(root: str | Path) -> str:
    """Возвращает один язык или ``polyglot`` для смешанного проекта."""
    languages = detect_languages(root)
    if len(languages) == 1:
        return languages[0]
    if len(languages) > 1:
        return "polyglot"
    return "java"


def detect_languages(root: str | Path) -> list[str]:
    """Языки, которые стоит индексировать.

    Малые примеси (меньше 5 файлов) не включаются, если есть основной язык:
    один тестовый `.py` не должен превращать Java-проект в polyglot.
    """
    root = Path(root)
    counts = count_sources(root)
    java_marker = any((root / marker).is_file() for marker in JAVA_MARKERS)
    kotlin_marker = any((root / marker).is_file() for marker in KOTLIN_MARKERS)
    cpp_marker = any((root / marker).is_file() for marker in CPP_MARKERS)
    python_marker = any((root / marker).is_file() for marker in PYTHON_MARKERS)

    has_java = counts["java"] >= 5
    has_kotlin = counts["kt"] >= 5 or (
        kotlin_marker and counts["kt"] > 0 and counts["java"] == 0
    )
    has_cpp = counts["cpp"] >= 5 or (cpp_marker and counts["cpp"] > 0)

    if python_marker and not java_marker:
        languages = ["python"]
        if counts["ts"] >= 5:
            languages.append("typescript")
        if has_java:
            languages.append("java")
        if has_kotlin:
            languages.append("kotlin")
        if has_cpp:
            languages.append("cpp")
        return languages
    if java_marker and not python_marker:
        if has_kotlin and not has_java:
            languages = ["kotlin"]
        else:
            languages = ["java"]
            if has_kotlin:
                languages.append("kotlin")
        if counts["py"] >= 5:
            languages.append("python")
        if counts["ts"] >= 5:
            languages.append("typescript")
        if has_cpp:
            languages.append("cpp")
        return languages

    candidates = [
        (language, counts[key])
        for language, key in (
            ("java", "java"),
            ("kotlin", "kt"),
            ("python", "py"),
            ("typescript", "ts"),
            ("cpp", "cpp"),
        )
        if counts[key] > 0
    ]
    if not candidates:
        return []

    if len(candidates) == 1:
        return [candidates[0][0]]

    total = sum(count for _, count in candidates)
    selected = [language for language, count in candidates if count >= 5]
    if has_cpp and "cpp" not in selected:
        selected.append("cpp")
    if not selected or (total <= 5 and not cpp_marker):
        selected = [max(candidates, key=lambda item: item[1])[0]]
    return selected


def source_count_for(counts: dict[str, int], language: str) -> int:
    """Сколько файлов относится к языку (polyglot — сумма всех)."""
    if language == "polyglot":
        return (
            counts.get("java", 0)
            + counts.get("kt", 0)
            + counts.get("py", 0)
            + counts.get("ts", 0)
            + counts.get("cpp", 0)
        )
    key = {
        "cpp": "cpp",
        "java": "java",
        "kotlin": "kt",
        "python": "py",
        "typescript": "ts",
    }.get(language)
    return counts.get(key, 0) if key else 0


def count_sources(
    root: Path,
    limit: int = 5000,
    *,
    include_fixture_dirs: bool | None = None,
) -> dict[str, int]:
    """Считает исходники поддерживаемых языков.

    Обход ограничен ``limit`` просмотренными файлами: для выбора профиля
    инструментов достаточно знать, есть ли исходники, а не их точное число.
    Каталоги ``fixtures`` пропускаются, если корень сам не является фикстурой.
    """
    root = Path(root)
    if include_fixture_dirs is None:
        include_fixture_dirs = include_fixtures()
    root_inside_fixtures = FIXTURE_DIR in root.parts
    skip_dirs = set(SKIP_DIRS)
    # target — build-каталог Java. Но в audit-проектах там может лежать
    # аудируемый репозиторий, поэтому без Java-маркера его не пропускаем.
    if not any((root / marker).is_file() for marker in JAVA_MARKERS):
        skip_dirs.discard("target")

    counts = {"cpp": 0, "java": 0, "kt": 0, "py": 0, "ts": 0}
    seen = 0
    for current, directories, files in os.walk(root):
        directories[:] = [
            name
            for name in directories
            if name not in skip_dirs
            and not name.startswith(".")
            and not name.startswith("cmake-build-")
        ]
        if not include_fixture_dirs and not root_inside_fixtures:
            directories[:] = [
                name for name in directories if name != FIXTURE_DIR
            ]
        for name in files:
            suffix = Path(name).suffix
            if suffix == ".java":
                counts["java"] += 1
            elif suffix in (".kt", ".kts"):
                counts["kt"] += 1
            elif suffix == ".py":
                counts["py"] += 1
            elif suffix in (".ts", ".tsx", ".js", ".jsx"):
                counts["ts"] += 1
            elif suffix in CPP_SUFFIXES:
                counts["cpp"] += 1
            seen += 1
            if seen >= limit:
                return counts
    return counts
