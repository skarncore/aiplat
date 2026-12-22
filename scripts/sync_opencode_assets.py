#!/usr/bin/env python3
"""Скопировать ассеты интеграции OpenCode внутрь пакета aiplat.

Канонические файлы лежат в ``integrations/opencode`` и
``plugins/opencode/aiplat-context``; эта копия попадает в wheel, чтобы
``aiplat opencode install`` работал из pipx/PyPI без клонирования репозитория.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "aiplat" / "opencode_assets"

FILES = {
    ROOT / "integrations/opencode/opencode.jsonc.template": ASSETS / "opencode.jsonc.template",
    ROOT / "integrations/opencode/aiplat-rules.md": ASSETS / "aiplat-rules.md",
}
DIRS = {
    ROOT / "integrations/opencode/agents": ASSETS / "agents",
    ROOT / "integrations/opencode/commands": ASSETS / "commands",
}
PLUGIN_FILES = (
    "index.js",
    "handoff.js",
    "reindex-scheduler.js",
    "package.json",
)


def sync() -> list[Path]:
    written: list[Path] = []
    for src, dest in FILES.items():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        written.append(dest)
    for src_dir, dest_dir in DIRS.items():
        dest_dir.mkdir(parents=True, exist_ok=True)
        for src in sorted(src_dir.glob("*.md")):
            dest = dest_dir / src.name
            shutil.copy2(src, dest)
            written.append(dest)
    plugin_src = ROOT / "plugins/opencode/aiplat-context"
    plugin_dest = ASSETS / "plugin"
    plugin_dest.mkdir(parents=True, exist_ok=True)
    for name in PLUGIN_FILES:
        dest = plugin_dest / name
        shutil.copy2(plugin_src / name, dest)
        written.append(dest)
    return written


if __name__ == "__main__":
    for path in sync():
        print(path.relative_to(ROOT))
