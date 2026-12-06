from __future__ import annotations

from pathlib import Path

import pytest

from aiplat.mcp_server import _resolve_root


def _project(tmp_path: Path, name: str = "project-a") -> Path:
    root = tmp_path / name
    (root / "backend").mkdir(parents=True)
    return root


def test_basename_of_current_project_resolves_to_cwd(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.delenv("AIPLAT_ROOT", raising=False)
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(root)

    assert _resolve_root("project-a") == root.resolve()


def test_basename_from_subdirectory_resolves_to_project_root(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.delenv("AIPLAT_ROOT", raising=False)
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(root / "backend")

    assert _resolve_root("project-a") == root.resolve()


def test_basename_of_sibling_project_resolves(tmp_path, monkeypatch):
    root = _project(tmp_path)
    other = tmp_path / "setup-workspace"
    other.mkdir()
    monkeypatch.delenv("AIPLAT_ROOT", raising=False)
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(other)

    assert _resolve_root("project-a") == root.resolve()


def test_absolute_and_relative_paths_still_work(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.delenv("AIPLAT_ROOT", raising=False)
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(tmp_path)

    assert _resolve_root(str(root)) == root.resolve()
    assert _resolve_root("project-a") == root.resolve()
    assert _resolve_root("./project-a/backend") == (root / "backend").resolve()


def test_pinned_root_accepts_basename_and_rejects_other(tmp_path, monkeypatch):
    root = _project(tmp_path)
    other = _project(tmp_path, "other")
    monkeypatch.setenv("AIPLAT_ROOT", str(root))
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(tmp_path)

    assert _resolve_root("") == root.resolve()
    assert _resolve_root("project-a") == root.resolve()
    assert _resolve_root(str(root)) == root.resolve()
    with pytest.raises(PermissionError, match="закреплён"):
        _resolve_root(str(other))


def test_project_id_without_shared_db_has_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("AIPLAT_ROOT", raising=False)
    monkeypatch.delenv("AIPLAT_DB", raising=False)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="AIPLAT_DB"):
        _resolve_root("prj_123")
