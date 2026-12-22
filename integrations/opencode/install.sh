#!/usr/bin/env bash
# Устанавливает глобальные настройки OpenCode из репозитория aiplat:
# конфиг (с мержем существующего), агентов, команды, правила и плагин.
# Тот же механизм доступен из pipx/PyPI: `aiplat opencode install`.
#
# Переменные:
#   AIPLAT_ROOT   — путь к репозиторию aiplat (по умолчанию: корень репо,
#                   из которого запущен скрипт, иначе ~/aiplat)
#   AIPLAT_PYTHON — python из venv (по умолчанию $AIPLAT_ROOT/.venv/bin/python)
#   PROJECTS_DIR  — папка проектов для permissions (по умолчанию ~/projects)
#   XDG_CONFIG_HOME — база конфига (по умолчанию ~/.config)

set -euo pipefail

INTEGRATION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$INTEGRATION_DIR/../.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"

if [ -z "${AIPLAT_ROOT:-}" ]; then
  if [ -d "$REPO_ROOT/src/aiplat" ]; then
    AIPLAT_ROOT="$REPO_ROOT"
  else
    AIPLAT_ROOT="$HOME/aiplat"
  fi
fi
AIPLAT_ROOT="$(cd "$AIPLAT_ROOT" && pwd)"
AIPLAT_PYTHON="${AIPLAT_PYTHON:-$AIPLAT_ROOT/.venv/bin/python}"
PROJECTS_DIR="${PROJECTS_DIR:-$HOME/projects}"

if [ ! -d "$AIPLAT_ROOT/src/aiplat" ]; then
  echo "Не найден aiplat в $AIPLAT_ROOT/src/aiplat." >&2
  echo "Укажите AIPLAT_ROOT=/путь/к/aiplat или клонируйте репозиторий." >&2
  echo "Без клона: pipx install 'aiplat-core[mcp]' && aiplat opencode install" >&2
  exit 1
fi
if [ ! -x "$AIPLAT_PYTHON" ]; then
  echo "Не найден python: $AIPLAT_PYTHON" >&2
  echo "Создайте venv: cd $AIPLAT_ROOT && python3 -m venv .venv && .venv/bin/pip install -e '.[mcp]'" >&2
  exit 1
fi

export PYTHONPATH="$AIPLAT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
"$AIPLAT_PYTHON" -m aiplat.cli opencode install \
  --config-dir "$CONFIG_DIR" \
  --projects-dir "$PROJECTS_DIR"

echo "Готово. Перезапустите OpenCode (или 'opencode service restart'), чтобы настройки применились."
