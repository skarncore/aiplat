"""Языконезависимый анализ кода."""

from .cpp import CppAdapter
from .java import AdapterUnavailable, JavaAdapter
from .kotlin import KotlinAdapter
from .models import CallEdge, CodeRelation, CodeSymbol, IndexMeta, IndexPayload
from .multi import MultiAdapter
from .python import PythonAdapter
from .queries import CodeIntel
from .registry import (
    build_adapter,
    count_sources,
    detect_language,
    detect_languages,
    source_count_for,
)
from .reindex import reindex_project
from .store import CodeIndexRepository
from .typescript import TypeScriptAdapter

__all__ = [
    "AdapterUnavailable",
    "CallEdge",
    "CodeIndexRepository",
    "CodeIntel",
    "CodeRelation",
    "CodeSymbol",
    "CppAdapter",
    "IndexMeta",
    "IndexPayload",
    "JavaAdapter",
    "KotlinAdapter",
    "MultiAdapter",
    "PythonAdapter",
    "TypeScriptAdapter",
    "build_adapter",
    "count_sources",
    "detect_language",
    "detect_languages",
    "reindex_project",
    "source_count_for",
]
