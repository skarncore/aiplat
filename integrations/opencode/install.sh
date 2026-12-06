#!/usr/bin/env bash
# Устанавливает глобальные настройки OpenCode из репозитория aiplat:
# конфиг, агентов, команды, правила и плагин. Существующие файлы
# сохраняются рядом с бэкапом.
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
STAMP="$(date +%Y%m%d-%H%M%S)"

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
  exit 1
fi
if [ ! -x "$AIPLAT_PYTHON" ]; then
  echo "Не найден python: $AIPLAT_PYTHON" >&2
  echo "Создайте venv: cd $AIPLAT_ROOT && python3 -m venv .venv && .venv/bin/pip install -e '.[mcp]'" >&2
  exit 1
fi

backup() {
  local file="$1"
  if [ -f "$file" ]; then
    cp "$file" "$file.bak.$STAMP"
    echo "Бэкап: $file.bak.$STAMP"
  fi
}

install_file() {
  local src="$1"
  local dest="$2"
  mkdir -p "$(dirname "$dest")"
  backup "$dest"
  cp "$src" "$dest"
  echo "Установлено: $dest"
}

render_config() {
  local src="$1"
  local dest="$2"
  python3 - "$src" "$dest" "$AIPLAT_ROOT" "$PROJECTS_DIR" <<'PY'
import pathlib
import sys

src, dest, aiplat_root, projects_dir = sys.argv[1:5]
text = pathlib.Path(src).read_text(encoding="utf-8")
text = text.replace("__AIPLAT_ROOT__", aiplat_root)
text = text.replace("__PROJECTS_DIR__", projects_dir)
pathlib.Path(dest).write_text(text, encoding="utf-8")
PY
}

# ── Конфиг ────────────────────────────────────────────────────────
SRC="$INTEGRATION_DIR/opencode.jsonc.template"
if [ ! -f "$SRC" ]; then
  echo "Не найден шаблон конфига: $SRC" >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Нужен python3 для рендера конфига." >&2
  exit 1
fi

TMP_CONFIG="$(mktemp)"
trap 'rm -f "$TMP_CONFIG"' EXIT
render_config "$SRC" "$TMP_CONFIG"
python3 "$INTEGRATION_DIR/validate-jsonc.py" "$TMP_CONFIG"

mkdir -p "$CONFIG_DIR"
backup "$CONFIG_DIR/opencode.jsonc"
mv "$TMP_CONFIG" "$CONFIG_DIR/opencode.jsonc"
echo "Установлено: $CONFIG_DIR/opencode.jsonc (AIPLAT_ROOT=$AIPLAT_ROOT)"

# ── Агенты и команды ──────────────────────────────────────────────
for dir in agents commands; do
  if [ -d "$INTEGRATION_DIR/$dir" ]; then
    while IFS= read -r -d '' file; do
      name="$(basename "$file")"
      install_file "$file" "$CONFIG_DIR/$dir/$name"
    done < <(find "$INTEGRATION_DIR/$dir" -type f -name '*.md' -print0)
  fi
done

# ── Правила ───────────────────────────────────────────────────────
if [ -f "$INTEGRATION_DIR/aiplat-rules.md" ]; then
  install_file "$INTEGRATION_DIR/aiplat-rules.md" "$CONFIG_DIR/aiplat-rules.md"
fi

# ── Плагин ────────────────────────────────────────────────────────
if [ -d "$REPO_ROOT/plugins/opencode" ]; then
  while IFS= read -r -d '' file; do
    rel="${file#"$REPO_ROOT/plugins/opencode/"}"
    install_file "$file" "$CONFIG_DIR/plugins/$rel"
  done < <(find "$REPO_ROOT/plugins/opencode" -type f -print0)
fi

echo "Готово. Перезапустите OpenCode (или 'opencode service restart'), чтобы настройки применились."
