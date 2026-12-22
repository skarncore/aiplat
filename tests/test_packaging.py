from __future__ import annotations

import tomllib
from pathlib import Path

from aiplat.codeintel.java import JavaAdapter


ROOT = Path(__file__).resolve().parents[1]


def test_indexers_live_inside_package():
    assert (ROOT / "src" / "aiplat" / "java" / "JavaIndexer.java").is_file()
    assert (
        ROOT / "src" / "aiplat" / "codeintel" / "ts" / "TSIndexer.mjs"
    ).is_file()


def test_java_indexer_source_resolves_to_package():
    source = JavaAdapter()._indexer_source()
    assert source == (ROOT / "src" / "aiplat" / "java" / "JavaIndexer.java").resolve()


def test_package_data_covers_indexers_and_license():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = data["tool"]["setuptools"]["package-data"]["aiplat"]
    assert "java/*.java" in patterns
    assert "codeintel/ts/*.mjs" in patterns
    assert "opencode_assets/*.template" in patterns
    assert "opencode_assets/agents/*.md" in patterns
    assert "opencode_assets/plugin/*.js" in patterns

    license_files = data["tool"]["setuptools"]["license-files"]
    assert "LICENSE" in license_files
    assert "NOTICE" in license_files
