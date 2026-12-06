"""Тесты нормализации путей в backfill_context_journal."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_context_journal.py"


def _load():
    spec = importlib.util.spec_from_file_location("backfill_context_journal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_normalize_relative_file(tmp_path):
    module = _load()
    target = tmp_path / "src" / "app.py"
    target.parent.mkdir()
    target.write_text("x", encoding="utf-8")

    assert module.normalize(tmp_path, "src/app.py") == "src/app.py"


def test_normalize_rejects_outside_root(tmp_path):
    module = _load()
    outside = tmp_path.parent / "outside.py"
    outside.write_text("x", encoding="utf-8")
    try:
        assert module.normalize(tmp_path, str(outside)) is None
    finally:
        outside.unlink()


def test_normalize_skips_dependencies_and_binaries(tmp_path):
    module = _load()
    dep = tmp_path / "node_modules" / "x.js"
    dep.parent.mkdir()
    dep.write_text("x", encoding="utf-8")
    binary = tmp_path / "app.apk"
    binary.write_text("x", encoding="utf-8")

    assert module.normalize(tmp_path, "node_modules/x.js") is None
    assert module.normalize(tmp_path, "app.apk") is None


def test_normalize_skips_missing_file(tmp_path):
    module = _load()
    assert module.normalize(tmp_path, "src/missing.py") is None
