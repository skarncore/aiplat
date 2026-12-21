# ai-platform

[English](README.en.md) | Русский

Локальная платформа для разработки с AI-агентами: оркестрация многоэтапных задач,
долговременная память и языконезависимый анализ кода.

Ядро не зависит от языка и модели. Сейчас поддерживаются Python,
TypeScript/JavaScript, Java, Kotlin и C/C++ (включая polyglot); новые языки
добавляются адаптерами с тем же JSON-контрактом.

## Если коротко

- **Понимает структуру кода**: находит функции, классы и методы, показывает
  вызовы, зависимости, API-маршруты и связи React-компонентов; поддерживает
  Python, JavaScript/TypeScript, Java, Kotlin и C/C++.
- **Помогает агенту не гадать**: даёт точные ссылки на код и показывает, где
  связь доказана, а где нет.
- **Помнит решения**: сохраняет договорённости, причины и условия, различает
  подтверждённое, предположения и устаревшее, умеет искать по смыслу и
  заменять старые записи.
- **Ведёт задачи**: план, шаги, прогресс, результат и приёмка; восстановление
  после сбоя.
- **Собирает контекст детерминированно**: пакет для передачи работы или сжатия
  истории собирается по правилам из главного, принятых решений, важных файлов
  и открытых вопросов, а не пересказывается моделью; при тех же данных
  результат тот же.
- **Экономит токены**: гибридная компактизация сохраняет обязательное ядро и
  короткий хвост свежего диалога вместо дорогой сводки всей истории; ответы по
  умолчанию краткие, полные — по запросу.
- **Встраивается в работу**: инструмент для AI-ассистентов, командная строка и
  плагин OpenCode; всё хранится локально, без обязательных внешних сервисов.
- **Полезно даже без кода**: в документационных проектах память, задачи и
  работа с контекстом продолжают работать.

## Что это даёт

**Граф кода**

- **Пять языков и polyglot**: Python, TypeScript/JavaScript, Java, Kotlin,
  C/C++ в одном графе; автоопределение языка, общий JSON-контракт адаптеров.
- **Граф кода без пересказа**: символы, вызовы, зависимости, `trace`, поиск
  по имени и токенам, `code_symbol_context` — символ, связи и знания о нём.
- **Точность связей**: `resolution=exact|external|unresolved`,
  `dispatch=direct|interface|virtual`, `internal_resolution_rate`,
  `unresolved_references`, `coverage` и `diagnostics`; внешние вызовы не
  считаются дефектом индексации.
- **React-связи**: `renders` (компонент → компонент) и `hook` (компонент →
  проектный `use*`) в графе.
- **FastAPI/Flask**: `route` от handler к объявленному пути.
- **Области вызовов**: `scope=prod|test|docs` у `callers`/`callees`;
  счётчики по всем областям и неразрешённые ссылки остаются в ответе.
- **Java без сборщика и сети**: JDK Compiler API, офлайн-резолв Maven/Gradle
  jar (включая Android/AAR); явный `--classpath` запоминается между проходами.
- **Безопасная переиндексация и быстрая проверка изменений**: `mtime`
  fast-path не хэширует файлы, у которых не изменились размер и время;
  инкрементальное обновление для всех адаптеров; файловый lock, включая
  Windows; автоиндексация через `AIPLAT_AUTO_INDEX`/`AIPLAT_AUTO_REINDEX`.

**Память и задачи**

- **Долговременная память** решений с provenance: `status`, `confidence`,
  `source_ref`, `valid_from`/`valid_to`, `meta`, `decision_id`.
- **Жизненный цикл знаний**: `hypothesis`/`confirmed`/`stale`,
  `memory_supersede`, `memory_mark_stale`, защита от дублей по `decision_id`.
- **Поиск памяти**: FTS5 trigram, русская морфология, `ё→е`, синонимы;
  `memory_search` по запросу и `symbol_id`, `memory_list` с фильтрами `kind`,
  `status`, `decision_id`, `source_ref`; `stale` скрыт по умолчанию.
- **Связь знаний с графом**: `symbol_id` при записи и поиске, знание в
  `code_symbol_context`; связь совещательная — переиндексация может сменить id.
- **Задачи**: план, шаги, зависимости, попытки, чекпоинты, события,
  `acceptance`, восстановление после падения (`task_recover`) и отмена.
- **Результаты задач**: append-only ревизии с `acceptance_met`/`acceptance_note`,
  `task_list`, `task_get`, `task_result`.

**Контекст и экономия**

- **Context pack** — детерминированное рабочее множество для handoff:
  бюджет, must-have, quality gate `packUsable`.
- **Session journal** — заметки, чекпоинты и handoff
  (`aiplat context note|checkpoint|pack`).
- **Hybrid-компакция** — must-have + хвост диалога вместо дорогой summary;
  fallback на модельную сводку и журнал метрик `.aiplat/compaction_events.jsonl`.
- **Экономия контекста**: меньше cache read и prompt при том же acceptance.
- **Меньше служебных токенов**: статус индекса по умолчанию краткий; полный
  ответ — только по `full=true`.

**Интеграция**

- **MCP-сервер**: 25 инструментов, stdio, один проект; профили
  `AIPLAT_TOOLS=auto|base|memory|all|graph|none`, инструкции под профиль;
  граф можно подключить вторым сервером `aiplat-graph`.
- **CLI**: `index`, `status`, `brief`, `find`, `callers`, `callees`, `trace`,
  `deps`, `memory`, `task`, `context`, `demo`.
- **Плагин OpenCode `aiplat-context`**: карточка проекта, session journal,
  hybrid-компакция, авто-переиндексация по изменениям файлов; ставится
  отдельно из `integrations/opencode/install.sh`.
- **Интеграция OpenCode**: MCP-конфиг, глобальные правила, агенты, команды.

## Демо

![aiplat demo](docs/assets/demo.gif)

Сценарий и demo-проект — в [`examples/demo`](examples/demo). Запись терминала:
[`docs/assets/demo.cast`](docs/assets/demo.cast).

## Замеры (наши задачи и сессии)

| Метрика | Результат |
|---|---|
| Context pack, 10 задач | acceptance 20/20, cache_read −65,7%, prompt_total −64,1% |
| Hybrid, 5 задач × 2 | acceptance 10/10, total −40,5%, cache −39,8%, время −49,3% |
| Поиск памяти | recall 1.0 против 0.0 у LIKE |
| 30 дней | 98,56% prompt — cache read; output+reasoning 0,19% |

Это внутренние замеры, а не универсальная гарантия. Подробности —
`docs/analysis/`.

## Документация

- [Быстрый старт](docs/09-quickstart.md)
- [Кейсы](docs/cases/README.md)
- [Обратная связь](docs/12-feedback.md)
- [Инструкция для модели](docs/10-agent-guide.md)
- [Публикация и монетизация](docs/11-publishing.md)
- [Архитектура](docs/02-architecture.md)
- [Context pack](docs/07-context-pack.md)
- [Поиск памяти](docs/08-memory-search.md)
- [История изменений](CHANGELOG.md)

## Языки

| Язык | Статус |
|---|---|
| Python | поддерживается |
| TypeScript / JavaScript | поддерживается |
| Java | поддерживается |
| Kotlin (`.kt`, `.kts`) | поддерживается, эвристический разбор |
| C/C++ (`.c`, `.h`, `.cc`, `.cpp`, `.cxx`, `.hpp`, `.hh`, `.hxx`) | поддерживается, эвристический разбор |
| Polyglot (Python + TS + Java + Kotlin + C/C++) | поддерживается |
| Go, Rust, C#, Swift, PHP, Ruby | не поддерживаются |

Код на неподдерживаемом языке не попадает в граф; память, задачи и
context pack работают независимо от языка.

## Статус

| Подсистема | Состояние |
| --- | --- |
| Состояние задач (SQLite, чекпоинты, события) | готово |
| Движок выполнения (зависимости, повторы, восстановление) | готово |
| Java-адаптер (JDK Compiler API, type attribution) | готово |
| Kotlin-адаптер (эвристический разбор) | готово |
| C/C++-адаптер (эвристический разбор, без компилятора) | готово |
| Python-адаптер (stdlib `ast`, без импорта кода) | готово |
| TypeScript/JavaScript-адаптер (TS Compiler API, Node — опционально) | готово |
| Polyglot: Python + TypeScript + Java + Kotlin + C/C++ в одном графе | готово |
| Индекс кода, callers/callees/trace, определение изменений (`mtime`-fast-path), безопасная инкрементальная переиндексация, Windows-lock | готово |
| Долговременная память (SQLite, provenance, актуальность, связь с символами) | готово |
| Управление памятью (get/list/supersede/stale, `meta` и `decision_id`) | готово |
| MCP-интерфейс для OpenCode (stdio, до 25 инструментов, профиль по проекту, компактный статус) | готово |
| Пошаговое исполнение задач агентом (план, попытки, чекпоинты) | готово |
| Результат задачи (append-only, приёмка, история ревизий) | готово |
| Graphiti + Neo4j | Neo4j 2026.10.0 и JDK 21 запущены; Graphiti 0.31.2 установлен; ждёт внешний LLM/embeddings |
| TAKT | 0.72.0 установлен, но вне критического пути; не используется |

## Быстрый старт

Из PyPI (дистрибутив `aiplat-core`, CLI — `aiplat`):

```sh
pipx install "aiplat-core[mcp]"
```

Из исходников:

```sh
git clone https://github.com/skarncore/aiplat.git
cd aiplat
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,mcp]"

# опционально: TypeScript/JavaScript-адаптер
(cd ts && npm install)

pytest -q                      # 298 тестов
aiplat demo                    # демо-задача: план → шаги → чекпоинты → события
```

Интеграция с OpenCode (MCP, правила, агенты, плагин) — в
[`integrations/opencode/README.md`](integrations/opencode/README.md).
PyPI-пакет содержит CLI и MCP; плагин и интеграция OpenCode в wheel не входят
и ставятся из исходников через `integrations/opencode/install.sh`.

## Команды CLI

Все команды принимают `--root <путь к проекту>` (по умолчанию текущий каталог)
и `--db <путь>` (по умолчанию `<root>/.aiplat/state.db`).

```sh
# индексация: язык определяется автоматически
aiplat index
aiplat index --language cpp                # auto|cpp|java|kotlin|python|typescript|polyglot
aiplat index --check                       # проверить готовность адаптера
aiplat index --full                        # принудительная полная переиндексация
aiplat index --source src/main/java --classpath target/classes
aiplat index --source src --source tests     # несколько корней; набор сохраняется

# состояние индекса и обнаружение изменений
aiplat status

# запросы к графу
aiplat find createUser
aiplat callees 'com.example.UserService#createUser(java.lang.String)'
aiplat callers 'com.example.Repository#save(java.lang.Object)'
aiplat trace 'com.example.Main#main(java.lang.String[])' --depth 3
aiplat deps --file src/main/java/com/example/UserService.java

# знания о проекте
aiplat memory add "События публикуются через outbox" --kind decision --confirmed
aiplat memory search --query outbox
aiplat memory get <knowledge_id>
aiplat memory list --decision-id D-001
aiplat memory supersede <knowledge_id> --text "..." --reason "уточнение"
aiplat memory stale <knowledge_id> --reason "передумали"

# context pack / session journal
aiplat context note --session <id> --kind file --ref src/app.py
aiplat context checkpoint --session <id> --task <id> --summary "handoff"
aiplat context pack --session <id> --task <id> --query "App" --budget 4000

# знание о конкретном символе (id берётся из aiplat find)
aiplat memory add "save проверяет вход" --confirmed --symbol demo.save
aiplat memory search --symbol demo.save
```

### Память: статусы и замена знаний

Знание хранится с провенансом: `status`, `confidence`, `source_ref`,
`valid_from`/`valid_to`, `superseded_by`, `meta_json`. Статусы:

* `hypothesis` — по умолчанию; непроверенное утверждение;
* `confirmed` — проверено человеком или тестом;
* `stale` — устарело; остаётся в истории и скрыто из обычного поиска.

`memory_add` в MCP создаёт `hypothesis` или `confirmed` (`confirmed=true`).
CLI дополнительно принимает `--confidence`, `--source` и `--ref`. Замена
версии — `memory_supersede` в MCP или `aiplat memory supersede` в CLI: новое
знание добавляется, старое переходит в `stale` со ссылкой `superseded_by`.
Пометить знание устаревшим без замены можно через `memory_mark_stale` или
`aiplat memory stale`.

Дисциплина для проекта: одно `confirmed`-знание на одно принятое решение,
`source_ref = docs/DECISIONS.md#d-xxx`, `meta.decision_id = D-xxx`. Подробнее —
`docs/03-mcp.md` и `docs/05-practice.md`.

Задачи через MCP (агент сам выполняет шаги, сервер хранит состояние):

```text
task_create(goal, steps=[{id:"plan", title:"План"}, {id:"apply", depends_on:["plan"]}])
task_step(task_id, "plan", "start")
task_step(task_id, "plan", "complete", output={"steps": [...]})
task_step(task_id, "apply", "start")
task_step(task_id, "apply", "complete")
task_status(task_id)          # ready, counts, checkpoint, последние события
task_list(status="done")      # список задач по статусу
task_get(task_id)             # алиас task_status
task_complete(task_id, summary="...", result={...}, acceptance_met=True)
task_result(task_id, history=False)  # последняя ревизия или история
task_recover(task_id)         # после падения: running → pending/failed
task_cancel(task_id)
```

`code_reindex` создаёт состояние проекта, если его ещё нет; остальные
MCP-инструменты требуют существующую БД. С `AIPLAT_AUTO_INDEX=1` сервер сам
создаёт состояние и индексирует проект при первом обращении, поэтому OpenCode
можно запускать в любом каталоге без ручного `aiplat index`. По умолчанию
переиндексация инкрементальная (`mode=noop|incremental|full`);
`incremental=false` форсирует полный проход. `source_roots` задаёт каталоги
исходников через `os.pathsep` (например, `src:tests`); явный набор сохраняется
и используется следующими полными переиндексациями.

Связь памяти с графом:

```text
code_symbol_context(symbol_id)        # символ + callers/callees + knowledge
memory_add(statement, symbol_id=...)  # привязать знание к символу
memory_search(symbol_id=...)          # знания только об этом символе
```

Идентификаторы символов задаёт адаптер языка.

Java:

* тип — `com.example.UserService`;
* метод — `com.example.UserService#createUser(java.lang.String)`;
* конструктор — `com.example.User#<init>(java.lang.String)`;
* поле — `com.example.UserService#repository`;
* файл — `file:src/main/java/com/example/UserService.java`.

Если один и тот же FQN объявлен в нескольких независимых модулях, id
квалифицируется: `core:com.acme.shared.Util#run()`. Уникальные имена сохраняют
короткий формат.

Python:

* модуль — `pkg.repo`;
* класс — `pkg.repo.Service`;
* функция — `pkg.repo.save`;
* метод — `pkg.repo.Service.save`;
* файл — `file:pkg/repo.py`.

## Точность графа

Связь помечается `resolution=exact`, только если адаптер доказал цель: Java —
компилятором по classpath, Python — статически по AST (локальные и
импортированные имена). Иначе — `unresolved` с текстом выражения; вызовы
импортированного внешнего кода и builtins помечаются `external` и не
считаются дефектом. Для методов дополнительно
указывается `dispatch`:

* `direct` — static/private/final;
* `interface` — цель объявлена в интерфейсе, рантайм-реализация статически
  недоказуема;
* `virtual` — переопределяемый метод класса.

Поэтому `callers` реализации интерфейсного метода пуст, пока нет доказанного
вызова: это честная граница точности, а не ошибка индексации.

TypeScript/JavaScript разрешается компилятором TypeScript (TS Compiler API
через Node, если адаптер доступен): его связи также получают
`resolution=exact`/`dispatch`. Kotlin и C/C++ разбираются эвристически:
`exact` ставится только для однозначно найденной локальной цели, остальные
вызовы остаются `unresolved`.

Явный `--classpath` запоминается в состоянии индекса и переиспользуется полной
индексацией, пока не изменились `pom.xml`/`build.gradle`. Если jar исчез или
набор очищен пустым значением, classpath собирается заново.

Python динамический, поэтому разрешаются только статически доказуемые вызовы:
функции и классы текущего модуля, импортированные имена, `self.method(...)`,
`ClassName().method(...)` и `module.func(...)`. Вызовы через атрибуты
неизвестных объектов, `getattr`, фабрики и `super()` остаются `unresolved` с
текстом выражения. Методы помечаются `dispatch=virtual`: подкласс может
переопределить вызов. Наследование разрешённых базовых классов пишется в
`code_relations` как `extends`, в том числе при импорте базы из другого модуля.

## Проекты без кода

Если в проекте нет исходников поддерживаемых языков (`.py`,
`.ts`/`.tsx`/`.js`/`.jsx`, `.java`, `.kt`/`.kts`, файлы C/C++) и маркеров
сборки (например, только документация), `aiplat index` завершается успешно:
язык определяется как `java`
(при равенстве приоритет у первого адаптера), файлов и символов — 0,
`stale=false`. Это норма, а не ошибка: Markdown не индексируется.

Практические следствия:

* `code_find_symbol`, `code_callers`, `code_trace` и другие инструменты графа
  возвращают пустой результат;
* `code_index_status` показывает `files=0`, `symbols=0`, `stale=false`;
* `code_reindex` не нужен и не даст новых данных — не запускайте его повторно;
* память и задачи работают как обычно: они не зависят от графа.

Для документационного проекта ценность дают `memory_*`, `task_*` и проектные
правила (`AGENTS.md`, журнал решений, индекс разделов) — см.
`docs/05-practice.md`.

## Структура

```
src/aiplat/
├── models.py        # доменные модели: план, задача, шаг
├── storage.py       # SQLite: схема, транзакции
├── tasks.py         # репозиторий задач, шагов, событий, чекпоинтов
├── orchestrator.py  # движок выполнения
├── memory.py        # долговременные знания и поиск
├── context.py       # context pack и session journal
├── mcp_server.py    # MCP-сервер
├── mcp_profile.py   # профили инструментов (AIPLAT_TOOLS)
├── cli.py           # CLI
├── codeintel/       # языконезависимый анализ кода
│   ├── models.py    # общая модель: символы, вызовы, зависимости
│   ├── store.py     # индекс кода в SQLite
│   ├── queries.py   # поиск, callers/callees, трассировка
│   ├── reindex.py   # no-op / частичное обновление / полный fallback
│   ├── registry.py  # выбор адаптера и автоопределение языка
│   ├── multi.py     # polyglot-слияние адаптеров
│   ├── lock.py      # файловый lock индексации
│   ├── paths.py     # общие правила обхода каталогов
│   ├── java.py      # адаптер Java
│   ├── java_dependencies.py # офлайн-резолв Maven/Gradle jar
│   ├── kotlin.py    # адаптер Kotlin (эвристический)
│   ├── python.py    # адаптер Python (stdlib ast)
│   ├── typescript.py # адаптер TypeScript/JavaScript
│   ├── ts/TSIndexer.mjs # анализатор TypeScript поверх TS Compiler API
│   └── cpp.py       # адаптер C/C++ (эвристический)
└── java/JavaIndexer.java  # анализатор Java поверх JDK Compiler API

scripts/bench_index.py # замер на синтетическом проекте
tests/fixtures/        # тестовые проекты (java-*, python-*, kotlin-*, cpp-*, ts-*)
docs/                  # исследование, архитектура, практика
```

## Документация

* `docs/01-research.md` — проверенные факты об окружении, вердикты по компонентам
  стека, риски.
* `docs/02-architecture.md` — границы подсистем, контракты, модель состояния,
  стратегия индексации и восстановления, ADR.
* `docs/03-mcp.md` — MCP-инструменты, подключение к OpenCode, лимиты и проверка.
* `docs/04-architecture-overview.md` — как работает платформа и в чём её ценность:
  контекст C4 L1, логическая архитектура, построение и чтение графа,
  BPMN-сценарий с диаграммами. Исходники — `docs/diagrams/`
  (`python3 docs/diagrams/generate.py`).

![Логическая архитектура aiplat](docs/diagrams/logical.svg)

![Как формируется и читается граф](docs/diagrams/graph-flow.svg)
* `docs/05-practice.md` — проверенная практика на документационном проекте:
  структура набора, дисциплина памяти, сессионная гигиена, метрики пилота.
* `docs/06-current-state.md` — текущее состояние, архитектура и отличия от
  встроенных инструментов OpenCode и похожих классов решений.
* `docs/07-context-pack.md` — сборка рабочего контекста: схема, CLI,
  бюджет, must-have, quality gate.
* `docs/analysis/2026-12-06-context-pack-eval.md` — результаты eval на
  исторических сессиях (recall 58,3% на коротком горизонте).

## Ограничения

* Анализ Java требует корректного classpath и JDK 17+. Maven/Gradle-модули
  индексируются отдельными javac-проходами: внутренние зависимости берутся из
  `pom.xml`/`build.gradle`, готовые каталоги классов используются как classpath.
  Внешние jar ищутся офлайн в локальных кэшах: Maven — `~/.m2/repository`
  (или `AIPLAT_MAVEN_REPO`, `settings.xml` `localRepository`), Gradle —
  `~/.gradle/caches/modules-2/files-2.1` (или `AIPLAT_GRADLE_CACHE`).
  Поддержаны Maven properties/dependencyManagement/classifier и Gradle
  координаты, version variables, `gradle.lockfile`, `gradle/libs.versions.toml`
  и локальный module cache. Сборщик (`mvn`/`gradle`) не запускается, сеть не
  используется. Явный `--classpath` имеет приоритет и отключает авторезолв;
  набор запоминается между проходами, пересобирается при изменении
  build-файлов или исчезновении jar и очищается пустым значением.
  Если jar нет локально, вызов остаётся `unresolved`, а в диагностике будет
  предупреждение с координатой. Diagnostics сохраняются в `index_meta` и
  доступны в `code_index_status` как `diagnostics` и `diagnostics_detail`.
  Gradle-зависимости разворачиваются транзитивно по POM из локального кэша:
  учитываются `compile`/`runtime`, пропускаются `test`/`provided`/`system` и
  `optional`, есть защита от циклов и лимиты `depth=8` / `nodes=400`, а для
  Kotlin Multiplatform ищется вариант `-jvm`. Для Android дополнительно
  подключается `android.jar` из SDK (`ANDROID_HOME`, `ANDROID_SDK_ROOT`,
  `AIPLAT_ANDROID_SDK` или стандартные пути), а AAR разворачивается в
  `classes.jar` из Gradle transforms; вложенные build-файлы модулей
  учитываются. Maven-транзитивные зависимости, parent POM, BOM-import и
  profiles пока не разворачиваются: разрешаются только зависимости и
  management в пределах прочитанных POM. Versionless-зависимости, версия
  которых задана в parent/BOM, также не разрешаются. Появление jar в локальном
  кэше без изменения build-файла не делает индекс устаревшим — после установки
  зависимости запустите `aiplat index --full`. Переопределённый в
  `settings.gradle` `projectDir` учитывается при разборе зависимостей. При
  неполном classpath часть вызовов останется `unresolved`, в том числе при
  частичной индексации.
* Одинаковые FQN в независимых модулях не смешиваются: их id получают префикс
  `<module>:`. Уникальные имена остаются в прежнем формате. Многомодульный
  проект при изменении переиндексируется целиком.
* Автопоиск исходников ограничен 9 уровнями вложенности и пропускает `.git`,
  `.hg`, `.svn`, `.venv`, `venv`, `node_modules`, `build`, `target`, `out`,
  `dist`, `__pycache__`, `.tox` и другие служебные каталоги; для нестандартной
  раскладки каталоги задаются явно (`--source` на уровне адаптера или
  `source_roots` в MCP). Наборы корней хранятся по адаптерам (`scopes`), а не
  как один общий корень: Python `src/`, TypeScript `source_roots` и Java
  проверяются независимо, поэтому polyglot-проект не расширяет чужую область
  при повторной индексации. TypeScript учитывает `source_roots` и не считает
  `tsconfig.json` исходным файлом.
* Python: `src/`-раскладка определяется автоматически (иначе индексируется
  корень); `tests/` не входит в индекс при наличии `src/`. Чтобы включить
  тесты, задайте корни явно (`--source` в CLI или `source_roots` в MCP) —
  выбранный набор сохраняется при полной переиндексации. Синтаксически
  сломанный файл попадает в `diagnostics`, остальные файлы индексируются.
  Динамические вызовы, re-exports, декораторы, меняющие сигнатуру, и атрибуты
  неизвестных объектов не разрешаются — это `unresolved`, а не догадка.
* Переиндексация безопасно инкрементальная: без изменений адаптер не
  запускается; при изменении существующих файлов без структурных изменений
  обновляются только изменённые файлы (поддерживаются Python, Java,
  TypeScript, Kotlin, C/C++ и polyglot). Для Java дополнительно требуется
  неизменная иерархия классов, модификаторы и сигнатуры символов; остальные
  исходники передаются javac через `-sourcepath`.
  Добавление/удаление файла или символа, смена иерархии, модификаторов или
  сигнатуры, синтаксическая ошибка — полная переиндексация. Частичное
  обновление выполняется в одной транзакции.
  Суффиксы исходников хранятся в метаданных индекса, поэтому новый `.py`
  обнаруживается в Python-проекте, а `.java` — в Java-проекте. Для Java в
  `code_files` входят `pom.xml`/`build.gradle`/`settings.gradle`, а также
  `gradle.lockfile` и `gradle/libs.versions.toml`; их правка и появление нового
  build-файла в корне или каталоге модуля делают индекс устаревшим.
  Многомодульный проект после такого изменения переиндексируется целиком.
* MCP-инструменты задач работают с уже инициализированным проектом (нужен
  `aiplat index`, существующая БД или `AIPLAT_AUTO_INDEX=1`). Сервер не
  исполняет шаги сам: агент
  вызывает `task_step`; после падения агента шаг остаётся `running`, его
  возвращает в работу `task_recover` с учётом уже потраченных попыток.
* Память хранится в SQLite; Graphiti/Neo4j установлены, но ещё не подключены.
  Замена версии знания доступна через `memory_supersede` и `memory_mark_stale`
  в MCP и `aiplat memory supersede`/`aiplat memory stale` в CLI. Связь знания с
  символом — совещательная: переиндексация может сменить идентификаторы, поэтому
  `code_symbol_context` честно возвращает `symbol_found=false`, сохраняя историю
  знаний. Жёсткого FK на `code_symbols` нет.
* MCP-сервер работает только по stdio и обслуживает один проект (рабочий каталог
  процесса); сетевого слушателя и аутентификации нет.
* Шаги выполняются в потоках одного процесса: падение процесса не отменяет
  уже начатые шаги, восстановление опирается на состояние в SQLite.

## Лицензия

Apache-2.0 — см. [LICENSE](LICENSE) и [NOTICE](NOTICE).
