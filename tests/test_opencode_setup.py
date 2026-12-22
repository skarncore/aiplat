from __future__ import annotations

import json
from pathlib import Path

import pytest

from aiplat.cli import main
from aiplat.opencode_setup import (
    ASSETS_DIR,
    install_opencode,
    parse_jsonc,
    strip_jsonc,
)

ROOT = Path(__file__).resolve().parents[1]


def test_opencode_assets_match_repository_sources():
    pairs = [
        (ROOT / "integrations/opencode/opencode.jsonc.template", ASSETS_DIR / "opencode.jsonc.template"),
        (ROOT / "integrations/opencode/aiplat-rules.md", ASSETS_DIR / "aiplat-rules.md"),
        (ROOT / "plugins/opencode/aiplat-context/index.js", ASSETS_DIR / "plugin/index.js"),
        (ROOT / "plugins/opencode/aiplat-context/handoff.js", ASSETS_DIR / "plugin/handoff.js"),
        (ROOT / "plugins/opencode/aiplat-context/reindex-scheduler.js", ASSETS_DIR / "plugin/reindex-scheduler.js"),
        (ROOT / "plugins/opencode/aiplat-context/package.json", ASSETS_DIR / "plugin/package.json"),
    ]
    for source, copy in pairs:
        assert copy.is_file(), copy
        assert copy.read_bytes() == source.read_bytes(), (source, copy)
    for subdir in ("agents", "commands"):
        source_dir = ROOT / "integrations/opencode" / subdir
        copy_dir = ASSETS_DIR / subdir
        names = sorted(p.name for p in source_dir.glob("*.md"))
        assert sorted(p.name for p in copy_dir.glob("*.md")) == names
        for name in names:
            assert (copy_dir / name).read_bytes() == (source_dir / name).read_bytes()


def test_install_opencode_creates_config_and_files(tmp_path):
    config_dir = tmp_path / "opencode"
    projects_dir = tmp_path / "projects"
    result = install_opencode(
        config_dir=config_dir,
        projects_dir=projects_dir,
        python="/opt/venv/bin/python",
        pythonpath="/opt/venv/lib/aiplat",
    )
    assert result["ok"] is True
    assert result["merged"] is False
    assert result["backups"] == []
    config_text = (config_dir / "opencode.jsonc").read_text(encoding="utf-8")
    config = parse_jsonc(config_text)
    assert "Проблемы и регрессии" in (config_dir / "aiplat-rules.md").read_text(encoding="utf-8")
    assert config["instructions"] == [str((config_dir / "aiplat-rules.md").resolve())]
    assert config["mcp"]["servers"]["aiplat"]["command"][0] == "/opt/venv/bin/python"
    assert config["mcp"]["servers"]["aiplat"]["environment"]["PYTHONPATH"] == "/opt/venv/lib/aiplat"
    graph = config["mcp"]["servers"]["aiplat-graph"]
    assert graph["codemode"] is False
    assert graph["environment"]["AIPLAT_TOOLS"] == "graph"
    plugin = config["plugins"][0]
    assert plugin["package"] == "./plugins/aiplat-context"
    assert plugin["options"]["python"] == "/opt/venv/bin/python"
    assert plugin["options"]["pythonpath"] == "/opt/venv/lib/aiplat"
    assert (config_dir / "agents/aiplat.md").is_file()
    assert (config_dir / "agents/reviewer.md").is_file()
    assert (config_dir / "commands/review.md").is_file()
    assert (config_dir / "plugins/aiplat-context/index.js").is_file()
    assert (config_dir / "plugins/aiplat-context/package.json").is_file()
    external = [r["resource"] for r in config["permissions"] if r["action"] == "external_directory"]
    assert f"{projects_dir.resolve()}/*" in external


def test_install_opencode_merges_existing_config(tmp_path):
    config_dir = tmp_path / "opencode"
    config_dir.mkdir()
    existing_text = """
{
  // пользовательские настройки
  "model": "custom/model",
  "compaction": { "buffer": 123 },
  "instructions": ["~/.config/opencode/my-rules.md"],
  "plugins": [
    { "package": "./plugins/custom", "options": { "x": 1 } },
    {
      "package": "./plugins/aiplat-context",
      "options": { "python": "/old/python", "compaction_mode": "model", "root": "/my/project" }
    }
  ],
  "mcp": {
    "servers": {
      "custom": { "type": "local", "command": ["custom"] },
      "aiplat": {
        "type": "local",
        "command": ["/old/python", "-m", "aiplat.mcp_server"],
        "environment": { "MY_VAR": "keep", "PYTHONPATH": "/old/src" }
      }
    }
  },
}
"""
    (config_dir / "opencode.jsonc").write_text(existing_text, encoding="utf-8")
    result = install_opencode(
        config_dir=config_dir,
        projects_dir=tmp_path / "projects",
        python="/new/python",
        pythonpath="/new/src",
        stamp="20261222-000000",
    )
    assert result["merged"] is True
    assert any(p.endswith("opencode.jsonc.bak.20261222-000000") for p in result["backups"])
    config = json.loads((config_dir / "opencode.jsonc").read_text(encoding="utf-8"))
    assert config["model"] == "custom/model"
    assert config["compaction"] == {"buffer": 123}
    assert "~/.config/opencode/my-rules.md" in config["instructions"]
    assert str((config_dir / "aiplat-rules.md").resolve()) in config["instructions"]
    plugins = {p["package"]: p for p in config["plugins"]}
    assert "./plugins/custom" in plugins
    aiplat_plugin = plugins["./plugins/aiplat-context"]
    assert aiplat_plugin["options"]["python"] == "/new/python"
    assert aiplat_plugin["options"]["pythonpath"] == "/new/src"
    assert aiplat_plugin["options"]["compaction_mode"] == "model"
    assert aiplat_plugin["options"]["root"] == "/my/project"
    servers = config["mcp"]["servers"]
    assert servers["custom"]["command"] == ["custom"]
    assert servers["aiplat"]["command"][0] == "/new/python"
    assert servers["aiplat"]["environment"]["MY_VAR"] == "keep"
    assert servers["aiplat"]["environment"]["PYTHONPATH"] == "/new/src"
    assert servers["aiplat-graph"]["codemode"] is False
    assert "permissions" in config


def test_install_opencode_rejects_broken_existing_config(tmp_path):
    config_dir = tmp_path / "opencode"
    config_dir.mkdir()
    broken = "{ broken json"
    config_path = config_dir / "opencode.jsonc"
    config_path.write_text(broken, encoding="utf-8")
    with pytest.raises(ValueError):
        install_opencode(config_dir=config_dir, projects_dir=tmp_path)
    assert config_path.read_text(encoding="utf-8") == broken


def test_strip_jsonc_handles_comments_strings_and_trailing_commas():
    raw = """
    {
      // comment
      "url": "https://example.com/a//b", /* block */
      "list": [1, 2,],
    }
    """
    assert json.loads(strip_jsonc(raw)) == {
        "url": "https://example.com/a//b",
        "list": [1, 2],
    }


def test_cli_opencode_install(tmp_path, capsys):
    config_dir = tmp_path / "opencode"
    projects_dir = tmp_path / "projects"
    rc = main(
        [
            "opencode",
            "install",
            "--config-dir",
            str(config_dir),
            "--projects-dir",
            str(projects_dir),
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert (config_dir / "opencode.jsonc").is_file()
    assert (config_dir / "aiplat-rules.md").is_file()
    assert (config_dir / "plugins/aiplat-context/index.js").is_file()
