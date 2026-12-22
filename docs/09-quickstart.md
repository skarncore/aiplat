# Быстрый старт для человека

[English](en/09-quickstart.md) | Русский

Дата: 2026-12-07.

## Что нужно

- Python 3.11+;
- OpenCode (для MCP-режима);
- опционально: JDK 17+ для Java-проектов, Node 20+ для TypeScript/JavaScript.

## 1. Установка

Из PyPI (дистрибутив `aiplat-core`, CLI — `aiplat`):

```sh
pipx install "aiplat-core[mcp]"
aiplat opencode install --projects-dir ~/projects
```

Из исходников:

```sh
git clone https://github.com/skarncore/aiplat.git
cd aiplat
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp]"

# опционально: TypeScript/JavaScript-адаптер
(cd ts && npm install)          # для установки из репозитория
# для wheel/pip-установки: npm i -g typescript
```

PyPI-пакет содержит CLI, MCP и ассеты интеграции OpenCode. Команда
`aiplat opencode install` ставит конфиг (с мержем существующего), правила,
агентов, команды и плагин в `~/.config/opencode`. Из исходников то же делает
`integrations/opencode/install.sh`.

Проверка:

```sh
.venv/bin/aiplat --help
.venv/bin/python -m pytest -q
```

## 2. Индексация проекта

```sh
.venv/bin/aiplat --root /path/to/project index
.venv/bin/aiplat --root /path/to/project status
.venv/bin/aiplat --root /path/to/project brief
```

Язык определяется автоматически: `python`, `typescript`, `java`, `kotlin`,
`cpp` или `polyglot`. Принудительно:

```sh
.venv/bin/aiplat --root /path/to/project index --language python
```

## 3. Подключение к OpenCode (MCP)

В `~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "mcp": {
    "servers": {
      "aiplat": {
        "type": "local",
        "command": [
          "/ABS/PATH/aiplat/.venv/bin/python",
          "-m",
          "aiplat.mcp_server"
        ],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/ABS/PATH/aiplat/src",
          "AIPLAT_AUTO_INDEX": "1",
          "AIPLAT_AUTO_REINDEX": "1"
        },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

Замените `/ABS/PATH/aiplat` на реальный путь. Затем:

```sh
opencode mcp list     # aiplat должен быть connected
```

## 4. Плагин контекста и компакции (опционально)

Плагин `aiplat-context` даёт:

- карточку проекта и context pack в инструкциях;
- journal прочитанных/изменённых файлов;
- checkpoint и hybrid-handoff при компакции;
- JSONL-аналитику компакций.

Установка из PyPI/pipx:

```sh
aiplat opencode install --projects-dir ~/projects
opencode plugin list   # aiplat.context
```

Или из репозитория:

```sh
cd /path/to/aiplat
./integrations/opencode/install.sh
```

Оба способа используют один механизм: конфиг подставляет реальный путь к
aiplat, существующий `opencode.jsonc` мержится (бэкап `*.bak.*`), остальные
файлы ставятся с бэкапами. При необходимости задайте `--config-dir` (для
источников — `AIPLAT_ROOT` и `PROJECTS_DIR`). Подробнее —
[`integrations/opencode/README.md`](../integrations/opencode/README.md).

Опции плагина в `opencode.jsonc`:

```jsonc
"plugins": [
  {
    "package": "./plugins/aiplat-context",
    "options": {
      "python": "<AIPLAT_ROOT>/.venv/bin/python",
      "pythonpath": "<AIPLAT_ROOT>/src",
      // Если OpenCode запущен не из корня проекта:
      // "root": "/abs/path/to/project",
      "compaction_mode": "hybrid"
    }
  }
]
```

`compaction_mode`: `model` | `deterministic` | `hybrid`.
По умолчанию рекомендуется `hybrid`, с fallback на модель при слабом pack.

Если OpenCode запущен в родительском воркспейсе, а проект лежит во вложенном
каталоге, задайте `plugins[].options.root` — абсолютный путь к проекту. Он
должен совпадать с `cwd` MCP-сервера и его `AIPLAT_ROOT`, иначе плагин и MCP
будут писать в разные `.aiplat/state.db`. Несуществующий путь отключает
плагин с ошибкой в логе, а не подменяется каталогом сессии.

## 5. После обновления aiplat

Новый код MCP-сервера подхватывается **новым процессом**. Если сервис уже
запущен:

```sh
opencode service restart
opencode mcp list
opencode plugin list
```

Сессии и история сохраняются. Если инструмент всё ещё не виден — начните
новую сессию: список MCP-инструментов фиксируется при подключении.

Плагин (`compaction_mode`, journal, JSONL) перезагружается при сохранении
конфига; для него достаточно `location/reload` или сохранения `opencode.jsonc`.

## 6. Первые запросы

```text
Где реализован <символ> и кто его вызывает?
Запомни решение: ...
Создай задачу на ... с acceptance ...
Собери context pack для текущей задачи.
```

## 7. Проверка

```sh
opencode mcp list          # aiplat connected
opencode plugin list       # aiplat.context
.venv/bin/aiplat --root /path/to/project brief
```
