# Проверка OpenCode + MCP `aiplat` (2026-10-23)

Проверяли основной путь: OpenCode как runtime, MCP-сервер `aiplat` как источник
графа кода, памяти и задач. Проект — `~/aiplat`.

## Итог

Путь работает. Агент OpenCode видит инструменты `aiplat`, вызывает их и получает
корректные данные. Отдельно проверен штатный запуск из каталога проекта:
`opencode run --standalone` внутри `aiplat` вызвал `code_index_status`
без параметров и получил индекс этого проекта.

## Что проверено

Индекс (проект `prj_a52b0e24dd11`):

- `code_project_info` — `aiplat`, Java, `jdk-compiler`, 10 файлов,
  33 символа, 24 вызова, 6 unresolved, `stale: false`.
- `code_index_status` — то же состояние, изменений нет.
- `code_reindex` (`language: auto`, `incremental: true`) — `mode: noop`,
  `reused: true`, файлов переиндексировано 0.

Граф кода:

- `code_find_symbol("UserService")` — 4 символа: класс, конструктор, поле,
  метод `createUser`.
- `code_callers("...UserService#createUser(...)")` — 1 вызывающий:
  `com.example.Main#main`, `resolution: exact`, `dispatch: virtual`.
- `code_callees(...)` — 3 вызова: `User.<init>`, `Repository.save`,
  `Repository.findById`; у интерфейсных вызовов `dispatch: interface`.
- `code_trace(..., direction: callees, depth: 3)` — 4 узла, 4 ребра,
  глубина 1–2, `truncated: false`.
- `code_definition(file, line=12)` — корректно вернул `createUser`.
- `code_dependencies(module: "tests/fixtures/java-multi/app")` — исходящий
  `import` на `com.acme.core.Calculator`.
- `code_symbol_context(...)` — символ + callers + callees + привязанные знания.

Память:

- `memory_add` — создано знание `kn_redacted` (hypothesis, `source_ref:
  opencode-mcp-e2e-2026-10-23`), привязано к `createUser`.
- `memory_search` по тексту и по `symbol_id` — находит это знание.
- `code_symbol_context` — знание попало в срез символа.

Задачи:

- `task_create` — задача `task_redacted` с двумя шагами и зависимостью.
- `task_step(start)` — шаг перешёл в `running`, второй шаг остался `pending`
  и не готов.
- `task_recover` — прерванный шаг вернулся в `pending`, попытка учтена
  (`attempts: 1`).
- Повторный `start` и `complete` — шаг `done`, следующий шаг стал `ready`.
- `task_status` без `task_id` — вернул последнюю задачу; итог `done`, 2/2 шага.
- События: `task_created`, `task_started`, `step_started`, `step_recovered`,
  `task_recovered`, `step_started`, `step_done`, `step_started`, `step_done`,
  `task_done`.

## Найденные особенности

1. **После правки глобального конфига нужен `opencode reload`.**
   До перезагрузки `opencode mcp list` печатал `No MCP servers configured`,
   хотя `opencode debug config` уже показывал `mcp.servers.aiplat`.
   После `opencode reload` — `✓ aiplat connected`, инструменты появились в
   каталоге сессии. Сразу после `reload` первый `mcp list` может успеть
   показать пустой список, пока сервис перезапускается; повторный вызов
   показывает `connected`.

2. **`cwd: "."` привязывает сервер к каталогу сессии.**
   В сессии, открытой в `setup-workspace`, сервер искал
   `setup-workspace/.aiplat/state.db` и возвращал `FileNotFoundError`.
   Теперь включён `AIPLAT_AUTO_INDEX=1`: первый вызов инструмента сам создаёт
   состояние и индексирует текущий каталог. Проверено в `setup-workspace`
   (1 файл, 3 символа) и в чистом временном проекте (1 файл, 4 символа).
   К другому проекту можно обратиться явно через `project` с абсолютным путём.

3. **Параметр `project` принимает абсолютный путь.**
   Для запроса по `prj_...` требуется `AIPLAT_DB` — иначе сервер откажет.

4. **`language: auto` переиспользует язык прошлой индексации.**
   Текущий индекс `aiplat` — Java-фикстуры из `tests/fixtures`, а не
   Python-исходники. Чтобы переключить индекс на Python, нужен явный
   `code_reindex(language: "python", incremental: false)`; это заменит
   текущий индекс, поэтому решение за пользователем.

## Доступ из других проектов

Добавлена ленивая автоиндексация в MCP-сервере `aiplat`:

- флаг `AIPLAT_AUTO_INDEX=1` включает поведение (по умолчанию выключено);
- при первом обращении к проекту сервер создаёт `.aiplat/state.db`,
  регистрирует проект и индексирует его (`language: auto`);
- повторные обращения видят готовый индекс и ничего не пересобирают;
- автоиндексация работает и для `project` с абсолютным путём к другому
  каталогу;
- файловая блокировка `<state.db>.lock` не даёт двум серверам одновременно
  индексировать один проект.

Изменения в `aiplat`: `src/aiplat/mcp_server.py`,
`tests/test_mcp_autoindex.py`, README и `docs/03-mcp.md`. Тесты: 118 passed.

## Агент `aiplat`

Добавлен `global/agents/aiplat.md` (`mode: all`): его можно выбрать основным
агентом или вызвать как сабагента. Проверка:

```sh
opencode run --standalone --agent aiplat --auto \
  "Проверь состояние индекса и найди символ main"
```

Агент вызвал `code_index_status` и `code_find_symbol`, вернул `project_id`,
`files`, `symbols`, `stale` и `symbol_id`. Права: `edit`, `shell`, `subagent`,
`webfetch`, `websearch`, `browser_*`, `opencode_*` запрещены; чтение, `glob` и
`grep` разрешены. Промпт требует сначала идти в aiplat и не подменять граф
чтением файлов.

## Тестовые данные

Проверка оставила в `.aiplat/state.db` (каталог в `.gitignore`):

- знание `kn_redacted`;
- задачу `task_redacted` в статусе `done`.

## Воспроизведение

```sh
cd ~/aiplat
opencode mcp list            # ожидается: ✓ aiplat connected
opencode run --standalone --auto \
  "Вызови aiplat code_index_status без project и верни JSON"
```

Если сервер не виден после правки конфига:

```sh
opencode reload
opencode mcp list
```
