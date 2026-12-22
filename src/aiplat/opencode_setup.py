"""Установка интеграции OpenCode из wheel или репозитория.

Модуль не зависит от рабочего каталога проекта: ассеты лежат рядом с
пакетом (``opencode_assets``), а пути к Python и PYTHONPATH вычисляются по
текущему установленному пакету. Поэтому одинаково работает и из
``pipx install aiplat-core``, и из исходников через
``integrations/opencode/install.sh``.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ASSETS_DIR = Path(__file__).resolve().parent / "opencode_assets"


def _assets_dir() -> Path:
    if not ASSETS_DIR.is_dir():
        raise FileNotFoundError(
            f"не найдены ассеты интеграции OpenCode: {ASSETS_DIR}"
        )
    return ASSETS_DIR


def strip_jsonc(text: str) -> str:
    """Убрать комментарии и висячие запятые из JSONC, сохранив строки."""
    out: list[str] = []
    i = 0
    length = len(text)
    in_string = False
    in_line = False
    in_block = False

    while i < length:
        char = text[i]
        nxt = text[i + 1] if i + 1 < length else ""

        if in_line:
            if char == "\n":
                in_line = False
                out.append(char)
            i += 1
            continue

        if in_block:
            if char == "*" and nxt == "/":
                in_block = False
                i += 2
                continue
            i += 1
            continue

        if in_string:
            out.append(char)
            if char == "\\" and nxt:
                out.append(nxt)
                i += 2
                continue
            if char == '"':
                in_string = False
            i += 1
            continue

        if char == '"':
            in_string = True
            out.append(char)
            i += 1
            continue

        if char == "/" and nxt == "/":
            in_line = True
            i += 2
            continue

        if char == "/" and nxt == "*":
            in_block = True
            i += 2
            continue

        out.append(char)
        i += 1

    stripped = "".join(out)

    # Убираем запятые перед закрывающими скобками вне строк.
    cleaned: list[str] = []
    i = 0
    in_string = False
    while i < len(stripped):
        char = stripped[i]
        if in_string:
            cleaned.append(char)
            if char == "\\" and i + 1 < len(stripped):
                cleaned.append(stripped[i + 1])
                i += 2
                continue
            if char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            cleaned.append(char)
            i += 1
            continue
        if char == ",":
            j = i + 1
            while j < len(stripped) and stripped[j] in " \t\r\n":
                j += 1
            if j < len(stripped) and stripped[j] in "}]":
                i += 1
                continue
        cleaned.append(char)
        i += 1
    return "".join(cleaned)


def parse_jsonc(text: str) -> dict[str, Any]:
    value = json.loads(strip_jsonc(text))
    if not isinstance(value, dict):
        raise ValueError("ожидался JSON-объект в корне конфига")
    return value


def package_pythonpath() -> str:
    import aiplat

    return str(Path(aiplat.__file__).resolve().parent.parent)


def default_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "opencode"


def _rules_path(config_dir: Path) -> str:
    resolved = config_dir.expanduser().resolve()
    if resolved == (Path.home() / ".config" / "opencode").resolve():
        return "~/.config/opencode/aiplat-rules.md"
    return str(resolved / "aiplat-rules.md")


def render_template_text(
    template: str,
    *,
    python: str,
    pythonpath: str,
    projects_dir: str,
    rules_path: str,
) -> str:
    return (
        template.replace("__AIPLAT_PYTHON__", python)
        .replace("__AIPLAT_PYTHONPATH__", pythonpath)
        .replace("__PROJECTS_DIR__", projects_dir)
        .replace("__RULES_PATH__", rules_path)
    )


def render_template(
    template: str,
    *,
    python: str,
    pythonpath: str,
    projects_dir: str,
    rules_path: str,
) -> dict[str, Any]:
    rendered = render_template_text(
        template,
        python=python,
        pythonpath=pythonpath,
        projects_dir=projects_dir,
        rules_path=rules_path,
    )
    return parse_jsonc(rendered)


def _merge_plugin(existing_plugins: Any, template_plugin: dict[str, Any]) -> list[Any]:
    plugins = copy.deepcopy(existing_plugins) if isinstance(existing_plugins, list) else []
    index = None
    for i, entry in enumerate(plugins):
        if isinstance(entry, dict) and "aiplat-context" in str(
            entry.get("package") or entry.get("name") or ""
        ):
            index = i
            break
    if index is None:
        plugins.append(copy.deepcopy(template_plugin))
        return plugins

    current = plugins[index]
    merged = copy.deepcopy(template_plugin)
    for key, value in current.items():
        if key != "options":
            merged[key] = copy.deepcopy(value)
    options = copy.deepcopy(template_plugin.get("options") or {})
    current_options = current.get("options")
    if isinstance(current_options, dict):
        for key, value in current_options.items():
            if key not in ("python", "pythonpath"):
                options[key] = copy.deepcopy(value)
    merged["options"] = options
    plugins[index] = merged
    return plugins


def _merge_server(
    template_server: dict[str, Any], current: dict[str, Any]
) -> dict[str, Any]:
    merged = copy.deepcopy(current)
    for key in ("type", "command", "cwd"):
        if key in template_server:
            merged[key] = copy.deepcopy(template_server[key])
    if "codemode" in template_server:
        merged["codemode"] = template_server["codemode"]
    env = copy.deepcopy(template_server.get("environment") or {})
    current_env = current.get("environment")
    if isinstance(current_env, dict):
        for key, value in current_env.items():
            if key not in env:
                env[key] = copy.deepcopy(value)
    if env:
        merged["environment"] = env
    if "timeout" not in merged and "timeout" in template_server:
        merged["timeout"] = copy.deepcopy(template_server["timeout"])
    return merged


def merge_config(
    existing: dict[str, Any],
    template: dict[str, Any],
    *,
    rules_path: str,
) -> dict[str, Any]:
    """Слить существующий конфиг с шаблоном.

    Настройки пользователя сохраняются; aiplat добавляет/обновляет только
    свои ключи: ``instructions``, ``plugins`` и ``mcp.servers.aiplat*``.
    Недостающие верхнеуровневые ключи берутся из шаблона.
    """
    merged = copy.deepcopy(template)
    for key, value in existing.items():
        if key not in ("mcp", "plugins", "instructions"):
            merged[key] = copy.deepcopy(value)

    existing_instructions = existing.get("instructions")
    if isinstance(existing_instructions, list):
        instructions = list(existing_instructions)
    elif isinstance(existing_instructions, str) and existing_instructions:
        instructions = [existing_instructions]
    else:
        instructions = list(template.get("instructions") or [])
    if rules_path not in instructions:
        instructions.append(rules_path)
    merged["instructions"] = instructions

    template_plugin = next(iter(template.get("plugins") or []), None)
    if template_plugin:
        merged["plugins"] = _merge_plugin(existing.get("plugins"), template_plugin)

    template_mcp = template.get("mcp") if isinstance(template.get("mcp"), dict) else {}
    template_servers = template_mcp.get("servers")
    if isinstance(template_servers, dict):
        existing_mcp = existing.get("mcp") if isinstance(existing.get("mcp"), dict) else {}
        mcp = copy.deepcopy(existing_mcp)
        servers = copy.deepcopy(existing_mcp.get("servers"))
        if not isinstance(servers, dict):
            servers = {}
        for name, template_server in template_servers.items():
            current = servers.get(name)
            if isinstance(current, dict):
                servers[name] = _merge_server(template_server, current)
            else:
                servers[name] = copy.deepcopy(template_server)
        mcp["servers"] = servers
        merged["mcp"] = mcp
    return merged


def _backup(path: Path, stamp: str) -> Path | None:
    if not path.exists():
        return None
    backup = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, backup)
    return backup


def _install_file(src: Path, dest: Path, stamp: str) -> tuple[Path, Path | None]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    backup = _backup(dest, stamp)
    shutil.copy2(src, dest)
    return dest, backup


def install_opencode(
    *,
    config_dir: str | Path | None = None,
    projects_dir: str | Path | None = None,
    python: str | None = None,
    pythonpath: str | None = None,
    assets_dir: str | Path | None = None,
    stamp: str | None = None,
) -> dict[str, Any]:
    assets = Path(assets_dir).resolve() if assets_dir else _assets_dir()
    config = (
        Path(config_dir).expanduser()
        if config_dir is not None
        else default_config_dir()
    )
    projects = (
        Path(projects_dir).expanduser()
        if projects_dir is not None
        else Path.home() / "projects"
    )
    projects = projects.resolve()
    python = python or sys.executable
    pythonpath = pythonpath or package_pythonpath()
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")

    template_path = assets / "opencode.jsonc.template"
    template_text = template_path.read_text(encoding="utf-8")
    rules_path = _rules_path(config)
    rendered_template = render_template_text(
        template_text,
        python=python,
        pythonpath=pythonpath,
        projects_dir=str(projects),
        rules_path=rules_path,
    )
    template = parse_jsonc(rendered_template)

    config_path = config / "opencode.jsonc"
    config.mkdir(parents=True, exist_ok=True)
    backups: list[str] = []
    installed: list[str] = []
    merged = False

    if config_path.exists():
        existing_text = config_path.read_text(encoding="utf-8")
        existing = parse_jsonc(existing_text)
        merged_config = merge_config(existing, template, rules_path=rules_path)
        backup = _backup(config_path, stamp)
        if backup:
            backups.append(str(backup))
        config_path.write_text(
            json.dumps(merged_config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        merged = True
    else:
        config_path.write_text(rendered_template, encoding="utf-8")
    installed.append(str(config_path))

    for subdir in ("agents", "commands"):
        src_dir = assets / subdir
        if not src_dir.is_dir():
            continue
        for src in sorted(src_dir.glob("*.md")):
            dest, backup = _install_file(src, config / subdir / src.name, stamp)
            installed.append(str(dest))
            if backup:
                backups.append(str(backup))

    rules_src = assets / "aiplat-rules.md"
    if rules_src.is_file():
        dest, backup = _install_file(rules_src, config / "aiplat-rules.md", stamp)
        installed.append(str(dest))
        if backup:
            backups.append(str(backup))

    plugin_src = assets / "plugin"
    if plugin_src.is_dir():
        plugin_dest = config / "plugins" / "aiplat-context"
        for src in sorted(plugin_src.rglob("*")):
            if not src.is_file():
                continue
            rel = src.relative_to(plugin_src)
            dest, backup = _install_file(src, plugin_dest / rel, stamp)
            installed.append(str(dest))
            if backup:
                backups.append(str(backup))

    return {
        "ok": True,
        "config_dir": str(config),
        "config": str(config_path),
        "merged": merged,
        "projects_dir": str(projects),
        "aiplat_python": python,
        "aiplat_pythonpath": pythonpath,
        "rules_path": rules_path,
        "installed": installed,
        "backups": backups,
    }
