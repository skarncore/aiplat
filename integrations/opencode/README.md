# Интеграция с OpenCode

Готовая конфигурация OpenCode для aiplat: глобальные настройки, права,
агенты, правила и плагин `aiplat-context`.

[English](README.en.md) | Русский

## Что входит

- `opencode.jsonc.template` — глобальный конфиг; `install.sh` подставляет
  реальный путь к aiplat и папку проектов.
- `aiplat-rules.md` — обязательные правила: граф, память, задачи.
- `agents/aiplat.md` — агент для MCP `aiplat`.
- `agents/reviewer.md` — сабагент только для чтения.
- `commands/review.md` — команда `/review`.
- `install.sh` — установка с резервной копией старых файлов.
- `validate-jsonc.py` — проверка синтаксиса JSONC без зависимостей.
- Плагин: `plugins/opencode/aiplat-context/` в корне репозитория.

## Установка

Сначала установите ядро (см. `docs/09-quickstart.md`), затем:

Из PyPI/pipx (без клонирования репозитория):

```sh
pipx install "aiplat-core[mcp]"
aiplat opencode install --projects-dir ~/projects
opencode service restart   # если сервис уже запущен
```

Из исходников:

```sh
git clone https://github.com/skarncore/aiplat.git ~/aiplat
cd ~/aiplat
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp]"

./integrations/opencode/install.sh
opencode service restart   # если сервис уже запущен
```

Оба способа используют один установщик: `install.sh` вызывает
`aiplat opencode install`. Пакет из PyPI уже содержит ассеты интеграции.

По умолчанию скрипт берёт `AIPLAT_ROOT` из корня репозитория, а папку
проектов — `~/projects`. Переопределить:

```sh
AIPLAT_ROOT=$HOME/aiplat \
AIPLAT_PYTHON=$HOME/aiplat/.venv/bin/python \
PROJECTS_DIR=$HOME/projects \
./integrations/opencode/install.sh
```

Скрипт проверит наличие `src/aiplat` и python из venv, отрендерит конфиг,
проверит JSONC и установит:

| Источник | Куда |
|---|---|
| `opencode.jsonc.template` | `~/.config/opencode/opencode.jsonc` |
| `agents/*.md` | `~/.config/opencode/agents/` |
| `commands/*.md` | `~/.config/opencode/commands/` |
| `aiplat-rules.md` | `~/.config/opencode/aiplat-rules.md` |
| `plugins/opencode/aiplat-context/` | `~/.config/opencode/plugins/aiplat-context/` |

Перед заменой существующие файлы сохраняются как `*.bak.<дата>`.
Существующий `opencode.jsonc` **мержится**: ваши модель, `compaction`,
другие MCP-серверы, плагины, правила и permissions сохраняются; aiplat
добавляет/обновляет свои ключи (`instructions`, `plugins`, `mcp.servers`
`aiplat` и `aiplat-graph`). Комментарии из старого JSONC при мерже не
сохраняются — они остаются в бэкапе. Можно указать свои каталоги:
`aiplat opencode install --config-dir ~/.config/opencode --projects-dir ~/my-projects`.

Путь к правилам в `instructions` должен быть с `~/` или абсолютным:
относительный путь OpenCode ищет от каталога проекта, а не от
`~/.config/opencode`, и молча пропускает.

## Логика прав

Правила в `permissions` читаются сверху вниз, **побеждает последнее
совпадение**:

| Что | Эффект |
| --- | --- |
| Чтение, поиск и правка файлов | `allow` — без вопросов |
| Доступ за пределы проекта | `ask` — подтверждение |
| `$PROJECTS_DIR/*` (по умолчанию `~/projects/*`) | `allow` — без вопросов |
| `~/.config/opencode/*` | чтение `allow`, правка `ask` |
| Любая shell-команда | `ask` — подтверждение |
| `ls`, `pwd`, `rg`, `grep`, `find`, `head`, `tail`, `jq`, `git status/diff/log/show` и т. п. | `allow` — без вопросов |
| `git commit`, `merge`, `push`, `reset`, `clean`, `checkout` | `ask` — подтверждение |

`policies` — жёсткие запреты, которые нельзя обойти кнопкой «Разрешить
всегда» и нельзя ослабить конфигом проекта:

- `sudo`, `doas`, `su`, `shutdown`, `reboot`, `diskutil`;
- `git push --force` / `git push -f`;
- чтение `~/.ssh/*`, `~/.aws/credentials`, `~/.config/gh/hosts.yml`.

### Как расширять allowlist

Добавляйте правило **после** общего
`{ "action": "shell", "resource": "*", "effect": "ask" }`.
Шаблон, оканчивающийся на `" *"`, покрывает и вызов без аргументов:

```jsonc
{ "action": "shell", "resource": "bun test *", "effect": "allow" },
{ "action": "shell", "resource": "npm run build *", "effect": "allow" },
```

Осторожно с командами, которые могут менять файлы или сеть (`cat`,
`sed -i`, `curl`, `npm install`): их лучше оставлять в режиме `ask`.

## Агенты и команда `/review`

- `agents/reviewer.md` — сабагент только для чтения: ему запрещён `edit`,
  поэтому `write`, `edit` и `patch` он вызвать не может. Shell наследуется
  от глобальных прав (ask + read-only allowlist).
- `commands/review.md` — `/review [что смотреть]`, запускает ревью в
  дочерней сессии через `reviewer`. Без аргументов ревьюит незакоммиченные
  правки и последний коммит.
- `agents/aiplat.md` — агент для графа кода, памяти и задач через MCP
  `aiplat`. Режим `all`: можно выбрать основным агентом или вызывать как
  сабагента.

## MCP-сервер `aiplat`

Глобальный конфиг подключает локальный MCP-сервер `aiplat` (stdio) из
`AIPLAT_ROOT`:

```jsonc
"mcp": {
  "servers": {
    "aiplat": {
      "type": "local",
      "command": ["<AIPLAT_ROOT>/.venv/bin/python", "-m", "aiplat.mcp_server"],
      "cwd": ".",
      "environment": {
        "PYTHONPATH": "<AIPLAT_ROOT>/src",
        "AIPLAT_AUTO_INDEX": "1",
        "AIPLAT_AUTO_REINDEX": "1"
      }
    }
  }
}
```

- `cwd: "."` — сервер закреплён за каталогом, в котором запущен OpenCode.
  `AIPLAT_AUTO_INDEX=1`: при первом обращении сервер сам создаёт
  `.aiplat/state.db` и индексирует каталог.
- После правки конфига выполните `opencode reload`; иначе
  `opencode mcp list` может показывать `No MCP servers configured`, хотя
  `opencode debug config` уже видит сервер.
- Проверка: `opencode mcp list` → `✓ aiplat connected`.
- End-to-end проверка: `docs/analysis/2026-10-23-opencode-mcp-e2e.md`.

Шаблон подключает и второй сервер `aiplat-graph` с `codemode: false` и
`AIPLAT_TOOLS=graph`: 10 инструментов графа видны модели напрямую, а память
и задачи остаются в основном `aiplat` (через Code Mode). В документационном
проекте профиль `graph` отдаёт пустой набор инструментов, чтобы не занимать
контекст.

## Плагин `aiplat-context`

`plugins/opencode/aiplat-context/index.js` делает четыре вещи:

1. На первом запросе сессии вызывает `aiplat brief` и кладёт в инструкции
   компактную карточку: язык, покрытие, `stale`, активные задачи, последние
   решения. Карточка обновляется после вызовов aiplat и после правок.
2. После `write`/`edit`/`patch` файла `.py`, `.java`, `.ts`, `.tsx` и др.
   планирует инкрементальную переиндексацию с задержкой 3 секунды. Ошибки
   плагина не роняют сессию: они пишутся в лог сервера.
3. Пишет session journal: `read` (первый раз на файл), `edit`/`write`/`patch`
   → `aiplat context note`. Содержимое файлов не сохраняется — только путь.
4. На hook `compaction` собирает `context pack`, пишет checkpoint и
   подставляет handoff в инструкции после компакции. Пакет содержит задачу,
   acceptance, решения, файлы/символы и gaps; код читается с диска по
   `file:line`.

Режимы компакции — `plugins[].options.compaction_mode`:

- `hybrid` (по умолчанию) — подменяет summary только если pack прошёл
  положительный гейт `packUsable`; иначе остаётся модельная summary, а в
  instructions.entry пишется обычная карточка проекта;
- `deterministic` — всегда детерминированный handoff;
- `model` — старое поведение, подмена только при `quality.degraded`.

Полезные параметры плагина:

- `options.root` — прибивает каталог проекта, если сессия OpenCode открыта в
  другом каталоге; относительный путь считается от каталога сессии. Путь
  должен существовать и быть каталогом, иначе плагин пишет ошибку в лог и
  отключается — лучше, чем молча создать вторую `.aiplat/state.db`. `root`
  должен совпадать с `cwd` и `AIPLAT_ROOT` MCP-сервера.
- `options.python`, `options.pythonpath` — интерпретатор и PYTHONPATH.
- `options.reindex_timeout` — таймаут `aiplat index` (по умолчанию 120 с).

Если правка пришла во время уже идущей переиндексации, плагин не теряет её:
после завершения запускается ровно один дополнительный проход.

Метрики компакций пишутся в `.aiplat/compaction_events.jsonl` (без текста
summary и секретов). Анализ: `scripts/analyze_compaction_events.py`.

## Структура

```
aiplat/
├── src/aiplat/                  # ядро
├── plugins/opencode/
│   └── aiplat-context/          # плагин OpenCode
├── integrations/opencode/
│   ├── opencode.jsonc.template
│   ├── aiplat-rules.md
│   ├── agents/
│   ├── commands/
│   ├── install.sh
│   └── validate-jsonc.py
└── docs/
```

## Подводные камни

- Глобальные права действуют во **всех** проектах. Узкие разрешения лучше
  держать в конфиге конкретного проекта.
- `shell` выполняется с правами вашего пользователя: allowlist — удобство,
  а не песочница.
- «Разрешить всегда» сохраняется в проект и не может отменить `deny` из
  `policies`.

## Лицензия

Apache-2.0 — см. [LICENSE](../../LICENSE).
