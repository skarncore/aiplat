# MCP-интерфейс

Сервер отдаёт агенту нужный фрагмент графа кода, знаний и состояния задач.
Реализация: `src/aiplat/mcp_server.py`, пакет `mcp` 2.3.0, транспорт stdio.

Как индекс формируется и как агент читает граф — `docs/04-architecture-overview.md`
§5.3.

## Запуск

```sh
# из корня проекта, который уже проиндексирован
python -m aiplat.mcp_server

# или с явным корнем
python -m aiplat.mcp_server --root ~/projects/my-project

# отдельная база (например, для отладки)
python -m aiplat.mcp_server --root <path> --db <path>/state.db
```

Переменные окружения:

| Переменная | Смысл |
| --- | --- |
| `AIPLAT_ROOT` | закрепить сервер за проектом; запросы к другим отклоняются |
| `AIPLAT_DB` | путь к SQLite; иначе `<root>/.aiplat/state.db` |
| `AIPLAT_AUTO_INDEX` | `1`/`true`: при первом обращении создать состояние и проиндексировать проект; по умолчанию выключено |
| `AIPLAT_AUTO_REINDEX` | `1`/`true`: при обращении обновлять устаревший индекс, если расхождений не больше 200 файлов; по умолчанию выключено |
| `AIPLAT_INCLUDE_FIXTURES` | `1`/`true`: индексировать каталоги `fixtures`; по умолчанию они исключены |
| `AIPLAT_TYPESCRIPT` | путь к пакету `typescript`; иначе поиск в проекте, `aiplat/ts` и глобальном npm |
| `AIPLAT_TOOLS` | профиль инструментов: `auto` (по умолчанию), `memory`, `base`, `all`, `graph`; см. «Профиль инструментов» |
| `AIPLAT_MAVEN_REPO` | локальный Maven-репозиторий; иначе `~/.m2/repository` или `localRepository` из `settings.xml` |
| `AIPLAT_GRADLE_CACHE` | Gradle module cache; иначе `~/.gradle/caches/modules-2/files-2.1` |

## Профиль инструментов

Сервер отдаёт не весь набор, а минимальный под содержимое проекта. При запуске
он просматривает корень (до 5000 файлов; `.git`, `.venv`, `node_modules`,
`target`, `cmake-build-*` и другие служебные каталоги пропускаются) и ищет
исходники поддерживаемых языков (`.java`, `.kt/.kts`, `.c/.h/.cc/.cpp/.cxx/
.hpp/.hh/.hxx`, `.py`, `.ts/.tsx/.js/.jsx`). `detect_language` для этого не
используется: профиль отвечает на вопрос «есть ли исходники», а не «какой язык
главный». Каталоги `fixtures` не считаются.

| Профиль | Когда выбирается | Инструменты |
| --- | --- | --- |
| `base` | исходников нет (документационный проект) | память (6), задачи (9), сведения о проекте (2) — всего 17 |
| `all` | есть исходники поддерживаемых языков (включая Kotlin и C/C++) | все 25 |
| `memory` | явно `AIPLAT_TOOLS=memory` | память (6) |
| `graph` | явно `AIPLAT_TOOLS=graph` и есть исходники | граф кода и сведения о проекте (10): `code_find_symbol`, `code_definition`, `code_callers`, `code_callees`, `code_trace`, `code_dependencies`, `code_symbol_context`, `code_reindex`, `code_project_info`, `code_index_status` |
| `none` | `AIPLAT_TOOLS=graph` в проекте без исходников | пусто (0 инструментов) |

`AIPLAT_TOOLS=auto` (по умолчанию) выбирает между `base` и `all`; `memory`,
`base`, `graph` задают профиль явно. `AIPLAT_TOOLS=graph` в документационном
проекте даёт пустой профиль `none`: отдельный сервер графа подключается, но
не занимает контекст модели. Неизвестное значение даёт предупреждение в stderr
и откат к `auto`. Инструкции сервера тоже зависят от профиля: в `base` и
`memory` они не предлагают скрытые инструменты графа, а `graph` прямо
предлагает начать исследование кода с `code_find_symbol`/`code_symbol_context`.

Профиль фиксируется при запуске процесса. Если в документационном проекте
появился код или изменился `AIPLAT_TOOLS`, переподключите MCP-сервер (или
запустите новую сессию): список инструментов открытой сессии не меняется.

Зачем это нужно: описания 25 инструментов — около 12 тыс. символов в полных
схемах и около 6 тыс. в компактном каталоге Code Mode. Профиль `base`
сокращает эту статью примерно вдвое, `memory` — примерно на 85%.

## Подключение к OpenCode V2

```jsonc
{
  "mcp": {
    "servers": {
      "aiplat": {
        "type": "local",
        "command": [
          "/абсолютный/путь/aiplat/.venv/bin/python",
          "-m",
          "aiplat.mcp_server"
        ],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/абсолютный/путь/aiplat/src",
          "AIPLAT_AUTO_INDEX": "1"
        },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

`cwd: "."` — рабочий каталог проекта; сервер видит только его индекс и знания.
С `AIPLAT_AUTO_INDEX=1` первый же вызов инструмента создаёт `.aiplat/state.db`
и индексирует этот каталог, поэтому OpenCode можно запускать в любом проекте
без ручного `aiplat index`. С учётом профиля инструменты появляются у агента
как `aiplat_<tool>` (в Code Mode — `tools.aiplat.<tool>`).

### Приоритет графа: отдельный сервер без Code Mode

Чтобы графовые инструменты были видны модели напрямую (и раньше `read`/`grep`),
добавьте второй сервер с профилем `graph` и `codemode: false`:

```jsonc
{
  "mcp": {
    "servers": {
      "aiplat": {
        "type": "local",
        "command": ["/абсолютный/путь/aiplat/.venv/bin/python", "-m", "aiplat.mcp_server"],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/абсолютный/путь/aiplat/src",
          "AIPLAT_AUTO_INDEX": "1"
        },
        "timeout": { "execution": 600000 }
      },
      "aiplat-graph": {
        "type": "local",
        "codemode": false,
        "command": ["/абсолютный/путь/aiplat/.venv/bin/python", "-m", "aiplat.mcp_server"],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/абсолютный/путь/aiplat/src",
          "AIPLAT_AUTO_INDEX": "1",
          "AIPLAT_AUTO_REINDEX": "1",
          "AIPLAT_TOOLS": "graph"
        },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

Первый сервер отвечает за память, задачи и полный набор в Code Mode; второй
отдаёт только 10 инструментов графа и сведений о проекте (≈1,5 тыс. токенов
в схемах на запрос) и не подключает их в документационных проектах. Это
дешевле, чем `codemode: false` для всех 25 инструментов (≈3,9 тыс. токенов).

После обновления кода сервера нужно переподключить MCP-сервер: долгоживущий
процесс держит старую версию модуля в памяти.

## Инструменты

| Инструмент | Аргументы | Назначение |
| --- | --- | --- |
| `code_project_info` | `project?`, `full?` | корень, язык, метаданные индекса, покрытие, `resolution_rate` и `internal_resolution_rate`, число недостающих файлов; по умолчанию classpath кратко |
| `code_find_symbol` | `name`, `query?`, `project?`, `kind?`, `limit?` | поиск символа по имени/полному имени; `query` — совместимый алиас `name`; результат `{count, symbols, items}` (`items` — алиас `symbols`) |
| `code_definition` | `file`, `line`, `project?` | определение по позиции |
| `code_callers` | `symbol_id?`, `symbol?`, `scope?`, `project?`, `limit?` | кто вызывает; `symbol` — id, имя, `file:line` или путь к файлу (кандидаты); только `exact`-рёбра, `unresolved_references` (с учётом `scope`) и счётчики `scopes`/`unresolved_scopes` |
| `code_callees` | `symbol_id?`, `symbol?`, `scope?`, `project?`, `limit?` | кого вызывает; `summary` по `exact`/`unresolved`/`external`, `scopes` |
| `code_trace` | `symbol_id?`, `symbol?`, `project?`, `direction?`, `depth?`, `limit?` | цепочка вызовов |
| `code_dependencies` | `project?`, `file?`, `module?`, `limit?` | импорты и связи |
| `code_symbol_context` | `symbol_id?`, `symbol?`, `name?`, `project?`, `knowledge_limit?`, `edge_limit?` | символ, вызовы, знания и связи `relations_out`/`relations_in` (`renders`, `hook`, `route`, `extends`, `implements`); `symbol`/`name` — id, имя, `file:line` или путь к файлу (возвращает кандидатов файла с `hint`) |
| `code_index_status` | `project?`, `full?` | метаданные, обнаружение изменений, покрытие, `resolution_rate` и `internal_resolution_rate`; по умолчанию classpath и списки изменений краткие |
| `code_reindex` | `project?`, `classpath?`, `language?`, `incremental?`, `source_roots?` | no-op / частичное обновление / полная переиндексация; создаёт state, если его нет |
| `task_create` | `goal?`, `title?`, `steps`, `project?`, `acceptance?`, `max_attempts?`, `max_total_steps?` | создать задачу и план; `title` — алиас `goal` |
| `task_status` | `task_id?`, `project?` | шаги, `ready`, счётчики, результат, `result_missing`, `acceptance_pending`, события |
| `task_get` | `task_id?`, `project?` | прочитать задачу по id; алиас `task_status`, без id — последняя |
| `task_list` | `status?`, `limit?`, `project?` | список задач с фильтром `pending`/`running`/`done`/`failed`/`cancelled` |
| `task_step` | `task_id`, `step_id`, `action`, `project?`, `output?`, `error?`, `reason?` | переход шага; не-объект `output` оборачивается в `{"value": ...}` |
| `task_recover` | `task_id`, `project?` | вернуть прерванные шаги |
| `task_cancel` | `task_id`, `project?`, `reason?` | отменить задачу; пишет результат `outcome=cancelled` |
| `task_complete` | `task_id?`, `summary`, `result?`, `acceptance_met?`, `acceptance_note?`, `project?` | записать результат и закрыть задачу, если все шаги терминальны; не-объект `result` оборачивается в `{"value": ...}` |
| `task_result` | `task_id?`, `history?`, `limit?`, `project?` | последний результат или история ревизий |
| `memory_search` | `query?`, `symbol_id?`, `project?`, `limit?`, `include_stale?` | знания проекта или символа |
| `memory_add` | `statement?`, `text?`, `title?`, `symbol_id?`, `project?`, `kind?`, `confirmed?`, `source_ref?`, `meta?`, `decision_id?` | сохранить знание; `text`/`title` — алиасы `statement`; `meta` и `decision_id` фиксируют происхождение |
| `memory_get` | `knowledge_id?`, `id?`, `project?` | одно знание по id; `id` — алиас `knowledge_id` |
| `memory_list` | `kind?`, `status?`, `decision_id?`, `source_ref?`, `limit?`, `include_stale?`, `project?` | список знаний с фильтрами |
| `memory_supersede` | `knowledge_id?`, `id?`, `statement?`, `text?`, `title?`, `reason?`, `kind?`, `confirmed?`, `source_ref?`, `meta?`, `project?` | заменить знание; старое станет `stale`; `id` — алиас `knowledge_id`, `text`/`title` — `statement` |
| `memory_mark_stale` | `knowledge_id?`, `id?`, `reason?`, `superseded_by?`, `project?` | пометить устаревшим без замены; `id` — алиас `knowledge_id` |

Резолвинг `project`: абсолютный путь, относительный путь (`../project-a`),
basename текущего проекта (`project-a` при `cwd=.../project-a`) или проекта-соседа
(`project-a` при `cwd=.../aiplat`). `prj_...` требует `AIPLAT_DB`; без
общей БД возвращается ошибка с подсказкой, а не `ValueError` без контекста.
`AIPLAT_ROOT` закрепляет сервер: basename закреплённого проекта разрешён,
другой путь — `PermissionError`.

Лимиты: `limit ≤ 200`, `depth ≤ 10`. `classpath` передаётся строкой, элементы
разделены `os.pathsep`. `source_roots` задаёт каталоги исходников явно
(например, `src:tests`): это смена конфигурации, поэтому выполняется полная
индексация, а набор сохраняется в состоянии проекта. Следующие полные проходы
без параметра используют сохранённый набор — иначе структурное изменение
молча откатило бы индекс к автообнаружению и потеряло `tests/`. Проект без
сохранённого набора индексируется как раньше. Готовые каталоги сборки
(`target/classes`,
`build/classes/java/main`) индексатор находит сам. В многомодульном Java-проекте
внутренние зависимости читаются из `pom.xml`/`build.gradle`, каждый модуль
получает свой classpath. Внешние jar по умолчанию ищутся офлайн в локальных
Maven/Gradle-кэшах (см. `AIPLAT_MAVEN_REPO`/`AIPLAT_GRADLE_CACHE`); отсутствующий
артефакт даёт warning и `unresolved`. Явный `classpath` имеет приоритет и
отключает авторезолв — он нужен для нестандартной раскладки или своего набора
jar. Набор запоминается в состоянии индекса и переиспользуется полной
индексацией, пока не изменились build-файлы; исчезнувший jar отбрасывается,
а пустое значение очищает сохранённый набор.

`resolution` у вызова бывает трёх видов:

- `exact` — цель найдена в индексе и это символ проекта;
- `external` — корень импортирован из пакета вне проекта или является
  builtin (`select`, `uuid4`, `print`, `useState`, `JSON.stringify`);
- `unresolved` — всё остальное: локальные объекты, DI, `self.session.*`,
  динамические вызовы.

`external` — не дефект, а граница проекта. Поэтому рядом с общим
`resolution_rate = exact / calls` есть `internal_resolution_rate =
exact / (calls − external)`: он показывает точность по своему коду.
`code_callers` по-прежнему отдаёт только `exact`-рёбра, но добавляет
`unresolved_references` — число неразрешённых ссылок с тем же именем
(верхняя оценка, не доказательство вызова). `code_callees` добавляет
`summary` с числом `exact`/`unresolved`/`external`. Для TypeScript внешность
определяется по объявлениям в `node_modules` и lib-файлах, поэтому требует
установленных зависимостей; без них вызовы остаются `unresolved`.

`symbol` в `code_callers`/`code_callees`/`code_trace` принимает `symbol_id`,
имя (`TrackCard`, `track card`, `track_card`) или `file:line`. При нескольких
совпадениях возвращаются `candidates` (до 5), рёбер нет: выбор остаётся за
агентом. `code_find_symbol` при отсутствии точного совпадения разбивает запрос
на токены (camelCase, snake_case) и ищет по имени, `qualified_name` и
сигнатуре.

Для React/TSX индексатор добавляет символьные связи: `renders` (компонент
рендерит компонент по JSX) и `hook` (компонент вызывает проектный `use*`).
Они дедуплицируются по паре «откуда → куда» и видны в
`code_symbol_context` как `relations_out`/`relations_in`. Внешние хуки
(`useState`, `useEffect`) остаются вызовами и в связи не попадают. Связи
строятся по AST, поэтому generic-синтаксис `<T>` в `.ts` не даёт ложных
`renders`.

Для FastAPI/Flask индексатор добавляет `route`: handler → объявленный путь,
например `route:GET /items`. Учитываются только роутеры, созданные в том же
модуле через `FastAPI`, `APIRouter`, `Flask` или `Blueprint`; динамические
пути и чужие декораторы пропускаются. Префикс роутера не подставляется —
хранится объявленный путь, поэтому `@router.get("")` даёт пустой путь.

`scope` у `code_callers`/`code_callees` — opt-in фильтр: `all` (по умолчанию),
`prod`, `test`, `docs`. Область определяется по пути: `tests/`, `__tests__/`,
`*.test.*`, `*.spec.*` — тесты; `docs/` — документация; остальное — prod.
Ответ всегда содержит `scopes` — счётчики по всем областям, даже когда включён
фильтр. Так фильтр не может скрыть вызовы: видно «prod: 1, test: 11».

`callers` с `scope` фильтрует и `unresolved_references`, а `unresolved_scopes`
показывает неразрешённые ссылки по областям всегда. Поэтому `scope=test` может
вернуть `callers: []`, но при этом `unresolved_references: 31` — это не «тесты
не вызывают», а «вызовы есть, но не разрешены». Счётчики `scopes` считают
только разрешённые рёбра; неразрешённые — отдельно.


`language` у `code_reindex`: `auto` (по умолчанию) пересматривает язык, а не
держит первый выбор навсегда. Если текущий адаптер пуст или новый набор заметно
доминирует (не меньше 5 файлов и не меньше двух раз против текущего), индекс
пересобирается. Смешанный проект (Python + TypeScript, Java + TypeScript и т.
п.) получает `language="polyglot"`, `adapter="multi"`: адаптеры запускаются по
отдельности, а символы, вызовы и импорты сливаются в один граф. Явно задаются
`cpp`, `java`, `kotlin`, `python`, `typescript` или `polyglot`. `classpath`
учитывается только Java-адаптером; Python индексируется по `<root>/src`, если
там есть `.py`, иначе по корню (автообнаружение не применяется, когда задан
`source_roots`); TypeScript/JS обходит корень, исключая `node_modules`, `dist`,
`build`, `.next`, `coverage` и фикстуры. C/C++ обходит `.c/.h/.cc/.cpp/.cxx/
.hpp/.hh/.hxx`, исключая `build`, `cmake-build-*`, `out` и фикстуры; локальные
заголовки сопоставляются с файлами проекта.

TypeScript-адаптер требует Node и пакет `typescript`. Пакет ищется в
`<root>/node_modules`, `<root>/frontend/node_modules`, `AIPLAT_TYPESCRIPT`, в
`aiplat/ts/node_modules` и в глобальном npm. Если его нет, `polyglot`
продолжает с остальными языками и добавляет warning в `diagnostics`;
Python/Java от этого не зависят.

Каталоги `fixtures` (в том числе `tests/fixtures`) не считаются исходниками:
ни при определении языка, ни при обходе. Исключение — когда корень сам лежит
внутри `fixtures` (так тестируются адаптеры). Вернуть фикстуры в индекс можно
через `AIPLAT_INCLUDE_FIXTURES=1`.

`code_reindex(incremental=true)` (по умолчанию) сначала сравнивает хеши
файлов. Если изменений нет, адаптер не запускается: ответ содержит
`mode="noop"`, `reused=true`. Для Python при неизменном наборе символов
обновляются строки только изменённых файлов. Для Java то же разрешено при
неизменной иерархии классов, модификаторах и сигнатурах символов; javac получает
изменённые файлы явно, а остальные исходники — через `-sourcepath`. Для
TypeScript строится полный `Program` (иначе не разрешить межфайловые вызовы),
но в payload и SQLite попадают только изменённые файлы. Kotlin и C/C++
обновляют только изменённые файлы при неизменном наборе символов. Polyglot делегирует
каждому адаптеру его файлы и сливает результат. Ответ:
`mode="incremental"`, `files_reindexed`. Добавление/удаление файлов или
символов, смена вида/владельца/модификаторов/сигнатуры, изменение иерархии, синтаксическая
ошибка и адаптер без частичного API откатываются к полной атомарной
переиндексации: `mode="full"` и, если был отказ от частичного пути,
`fallback_reason`. `incremental=false` и явный `source_roots` принудительно
включают полный путь.

Многомодульный Java-проект индексируется только полностью: частичный проход не
видит глобальную карту совпадающих FQN. Изменение `pom.xml`/`build.gradle` или
появление нового build-файла в корне/каталоге модуля также делает индекс
устаревшим и даёт `mode="full"`. Одинаковые FQN в разных
модулях имеют id с префиксом `<module>:` (например,
`core:com.acme.shared.Util#run()`); уникальные имена сохраняют короткий формат.

Если у проекта ещё нет `.aiplat/state.db`, `code_reindex` создаёт состояние и
регистрирует проект. С `AIPLAT_AUTO_INDEX=1` сервер делает то же самое при
первом обращении к проекту — в том числе когда `project` указывает на другой
каталог. Без этого флага остальные инструменты требуют существующее состояние;
это защищает от случайной записи в неверный каталог.

`code_index_status` сначала сверяется с диском (`check_stale`), затем читает
метаданные: успешная проверка снимает `stale`, поэтому ответ не бывает
противоречивым («индекс устарел» при «изменений нет»). Файлы с прежними
размером и `mtime` не хэшируются, поэтому проверка дешёвая даже на больших
проектах. Соединение с SQLite
открывается на вызов и закрывается в `finally` — долгая сессия агента не
исчерпывает файловые дескрипторы.

Ответы `code_index_status` и `code_project_info` содержат `coverage`:
`files / (files + added)`. `1.0` — всё, что найдено на диске, уже в индексе;
`0.0` — индекс пуст; `null` — docs-режим. `missing_files` — сумма изменённых,
удалённых и новых файлов, `changes` — разбивка по видам.

По умолчанию `code_index_status` отдаёт `classpath_count` и
`classpath_sample` (до 8 путей), а `changes` — счётчики и пример до 10 файлов.
Это экономит токены: полный список из 100 jar занимает тысячи символов.
Для диагностики передайте `full=true` — тогда вернётся прежний полный ответ.

### Ошибки инструментов

Доменные ответы (`not_found`, `invalid_argument`, `invalid_state`,
`forbidden`) возвращаются как структурированный `{"ok": false, ...}` с
`error_code` и не помечаются `isError`: «не найдено» не надо ретраить.
Неожиданные сбои и недоступный адаптер (нет JDK/Node) возвращаются как
MCP `isError=true`, чтобы агент не принял их за успешный вызов.

Проект без исходников поддерживаемых языков не получает пустой Java-индекс.
`auto` создаёт осознанный docs-режим: `mode="docs"`, `language="none"`,
`applicable=false`, `files=0`. Это не ошибка: `code_index_status` показывает
режим, графовые инструменты скрыты профилем `base`, память и задачи работают.
Если код появится, следующий `auto`-проход переключит проект в `mode="code"`.

## Задачи

Сервер хранит план, зависимости, попытки и чекпоинты, но **не исполняет шаги**:
это делает агент, вызывая `task_step`. Так в MCP нет произвольного серверного
рантайма.

```jsonc
// 1. Создать задачу (шаг "apply" ждёт "plan")
task_create({
  "goal": "Разобрать ошибку и применить патч",
  "steps": [
    {"id": "plan", "title": "План", "kind": "thought"},
    {"id": "apply", "title": "Патч", "kind": "edit", "depends_on": ["plan"]}
  ]
})
// → task.id = "task_..."; ready = ["task_...:plan"]

// 2. Захватить и закрыть шаг
task_step({"task_id": "task_...", "step_id": "plan", "action": "start"})
task_step({"task_id": "task_...", "step_id": "plan", "action": "complete",
           "output": {"steps": ["прочитать traceback", "найти вызов"]}})

// 3. Следующий шаг стал ready; status показывает прогресс
task_status({"task_id": "task_..."})
```

`step_id` можно передавать коротким (`plan`) или полным (`task_...:plan`).
`start` атомарно проверяет зависимости и учитывает попытку **до** работы:
повторный `start` вернёт ошибку, а не выполнит шаг ещё раз. `complete` принимает
`output` (JSON-объект), `fail` — `error`, `skip` — `reason`.

После падения агента шаг остаётся `running`. `task_recover` переводит его в
`pending` (попытки остались) или `failed` (попытки исчерпаны); завершённые шаги
не перезапускаются. `task_cancel` блокирует незавершённые шаги.

`task_create` и остальные инструменты требуют уже созданную БД проекта
(`aiplat index`, существующее состояние или `AIPLAT_AUTO_INDEX=1`). Без
`task_id` `task_status` возвращает последнюю задачу проекта.

### Результат задачи

Статус `done` сам по себе не содержит итога. Результат — отдельная
append-only таблица `task_results`, поэтому история ревизий не теряется:

```jsonc
task_complete({
  "task_id": "task_...",
  "summary": "Патч применён, тесты зелёные",
  "result": {"files": 3, "tests": 151},
  "acceptance_met": true,
  "acceptance_note": "проверено вручную"
})
// → task.status = "done", result.summary, result_missing = false

task_result({"task_id": "task_...", "history": true})
// → последняя ревизия + история (limit ≤ 50)
```

Правила:

- `task_complete` для незавершённой задачи требует, чтобы все шаги были
  терминальны; иначе ошибка со списком `open_steps`;
- для уже `done` добавляется новая ревизия, статус не меняется;
- `summary` обязателен (≤2000 символов), `result` — JSON-объект (≤64 КиБ);
  строка/список/число в `result` оборачиваются в `{"value": ...}`;
- `acceptance_met` — `true`, `false` или `null` («не проверялось»);
- `task_cancel`, `task_fail` и тупик плана пишут результат автоматически:
  `outcome=cancelled|failed`, `source=engine`;
- `task_status` показывает `result`, `result_missing`, `acceptance_pending`,
  `results_total` и `open_steps`;
- старые терминальные задачи без результата видны как `result_missing=true`.
  Восстановить их можно командой `aiplat task backfill-results` (явно, не
  автоматически); источник помечается `source=backfill`.

## Управление памятью

`memory_add` принимает `meta` (произвольный JSON-объект) и `decision_id`.
`decision_id` дублируется в `meta.decision_id`, поэтому знание можно найти
через `memory_list(decision_id="D-042")` или `memory_search`.

Если подтверждённое знание с таким `decision_id` уже есть:

* точное совпадение формулировки → возвращается существующая запись с
  `duplicate=true`, новая строка не создаётся;
* другая формулировка → старое знание автоматически переводится в `stale`,
  создаётся новое с `meta.supersedes=<old_id>`; ответ содержит `superseded`;
* если существующее знание `confirmed`, а новый вызов идёт с
  `confirmed=false`, черновик не записывается: возвращается подтверждённая
  запись с предупреждением.

Предупреждения (не ошибки) возвращаются в `warnings`:

* `confirmed=true` без `source_ref`;
* `kind="decision"` без `decision_id`.

`memory_supersede` делает замену явно, с `reason`; причина и ссылка на старую
запись сохраняются в `meta`. `memory_mark_stale` помечает знание устаревшим без
замены (`meta.stale_reason`). Оба инструмента работают только внутри проекта.

### Поиск

`memory_search` использует FTS5 trigram: подстрочный поиск без учёта регистра,
морфологию русских словоформ («тест» → «Тестирование»), нормализацию ё→е,
OR по токенам и ранжирование `bm25`. Небольшой словарь синонимов расширяет
запрос («структура» → «каталог/директория/папка»). Запросы короче 3 символов
идут через LIKE. Схема v6 хранит `knowledge_fts` и обновляет её триггерами.
Подробности: `docs/08-memory-search.md`.

## Знания о символах

`memory_add` может привязать знание к символу текущего индекса. `memory_search`
с `symbol_id` возвращает только знания этого символа; устаревшие по умолчанию
скрыты. `code_symbol_context` — готовый срез для агента:

```jsonc
// symbol_id берётся из code_find_symbol
memory_add({
  "statement": "save проверяет входные данные",
  "confirmed": true,
  "symbol_id": "pkg.repo.Service.save"
})

code_symbol_context({
  "symbol_id": "pkg.repo.Service.save",
  "knowledge_limit": 5,
  "edge_limit": 20
})
// → symbol, callers, callees, knowledge (со status/confidence/source),
//   knowledge_count (всего), knowledge_returned (в ответе),
//   stale_knowledge_count, index.stale
```

Связь с символом проверяется при записи: неизвестный `symbol_id` — ошибка
`KeyError`. При чтении связь совещательная: после переименования или
переиндексации `code_symbol_context` вернёт `symbol_found=false`, пустые вызовы
и сохранённые знания. Это история, а не доказательство существования символа.
Устаревшие знания по умолчанию не попадают в `knowledge`; их число видно в
`stale_knowledge_count`, а получить их можно через
`memory_search(..., include_stale=true)`. Контекст отдаёт не более 50 знаний и
200 рёбер на сторону; полный граф не передаётся.

## Жизненный цикл знаний

Знание — не плоская заметка, а запись с провенансом:

| Поле | Смысл |
| --- | --- |
| `status` | `hypothesis` (по умолчанию), `confirmed` (проверено), `stale` (устарело) |
| `confidence` | уверенность; по умолчанию 0.5 для гипотезы и 0.9 для подтверждённого |
| `source_type` / `source_ref` | происхождение; для решений — `docs/DECISIONS.md#d-xxx` |
| `valid_from` / `valid_to` | начало действия и момент устаревания |
| `superseded_by` | id знания, которое заменило это |
| `meta_json` | произвольные метаданные; в практике — `decision_id` |

`memory_add` создаёт гипотезу, а `confirmed=true` — подтверждённое знание.
Других статусов инструмент не принимает: `stale` выставляется только
устареванием. Замена версии и устаревание доступны в MCP
(`memory_supersede`, `memory_mark_stale`) и CLI (`aiplat memory supersede`,
`aiplat memory stale`). Из Python:

```python
from aiplat.memory import SqliteMemory
from aiplat.storage import Database

memory = SqliteMemory(Database(".aiplat/state.db"))
memory.supersede(project_id, old_id, "новое утверждение",
                 status="confirmed", source_ref="docs/DECISIONS.md#d-022")
```

`supersede` добавляет новую версию, копирует привязку к символам (если не задана
явно) и переводит старую в `stale` с `superseded_by`. Инвариант практики: у
одного принятого решения не должно быть двух `confirmed`-знаний; проверка
`scripts/check-consistency.py` (в проекте-пилоте) считает это ошибкой.

## Формат ответа

```json
{ "ok": true, "data": { } }
```

```json
{ "ok": false, "error": "проект не зарегистрирован: ...", "type": "FileNotFoundError" }
```

Ошибки не роняют сервер: агент получает текст и тип, чтобы исправить запрос
(например, выполнить `aiplat index` или вызвать `code_reindex`).

## Что сервер не делает

* не отдаёт весь граф и не выполняет произвольный код;
* не исполняет шаги задач: их выполняет агент, сервер лишь фиксирует переходы;
* не пишет в исходники проекта — только в собственную БД;
* не заменяет версии знаний сам: для этого есть явные `memory_supersede` и
  `memory_mark_stale`;
* не принимает `status`, `meta` и `valid_from`: статус выводится из
  `confirmed`, остальное заполняет вызывающий код;
* не ходит в сеть и не слушает порт (stdio);
* не выдаёт знания другого проекта: `project_id` проверяется в каждом запросе.

## Проверка

```sh
# интеграционные тесты поднимают сервер через stdio и вызывают инструменты
pytest tests/test_mcp_server.py tests/test_mcp_symbols.py -q

# ручная проверка списка инструментов и вызова
python - <<'PY'
import asyncio, json, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "aiplat.mcp_server"],
        env={**os.environ, "AIPLAT_ROOT": os.getcwd()},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print([tool.name for tool in (await session.list_tools()).tools])
            result = await session.call_tool("code_find_symbol", {"name": "createUser"})
            print(json.dumps(result.structuredContent, ensure_ascii=False, indent=2))

asyncio.run(main())
PY
```
