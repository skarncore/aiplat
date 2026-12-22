# Changelog

Формат — [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/),
версии — [SemVer](https://semver.org/lang/ru/).

## [1.7.0] — 2026-12-22

### Added

- `aiplat opencode install` — установка конфига, правил, агентов, команд и
  плагина OpenCode из wheel/pipx без клонирования репозитория. Ассеты
  интеграции упакованы в пакет `aiplat` и синхронизируются скриптом
  `scripts/sync_opencode_assets.py`.
- В шаблоне OpenCode добавлен второй MCP-сервер `aiplat-graph`
  (`codemode: false`, `AIPLAT_TOOLS=graph`): инструменты графа видны модели
  напрямую, память и задачи остаются в основном `aiplat`.

### Changed

- `integrations/opencode/install.sh` использует `aiplat opencode install`;
  существующий `opencode.jsonc` теперь мержится с сохранением пользовательских
  настроек (бэкап `*.bak.*`), а не заменяется целиком.
- `integrations/opencode/aiplat-rules.md` синхронизирован с актуальными
  правилами (приоритет графа, `task_get`/`task_list`).

## [1.6.0] — 2026-12-19

### Added

- C/C++-адаптер (`language="cpp"`, `adapter="cpp-heuristic"`): эвристический
  разбор `.c/.h/.cc/.cpp/.cxx/.hpp/.hh/.hxx` без компилятора и
  `compile_commands.json`. Индексируются пространства имён, классы/структуры/
  объединения/перечисления, поля, функции, методы и конструкторы (включая
  определения вне класса), локальные `#include`, наследование и вызовы;
  неоднозначные цели остаются `unresolved`. C/C++ участвует в автоопределении,
  polyglot-слиянии, профиле MCP `graph`, документации и автоиндексации плагина.

## [1.5.1] — 2026-12-18

### Fixed

- Kotlin-проекты больше не принимаются за docs-only: `auto`-индексация,
  `AIPLAT_TOOLS=graph` и автоиндексация MCP учитывают `.kt`/`.kts`, а плагин
  OpenCode переиндексирует их по изменению файлов.
- `brief`, context pack и handoff показывают `internal_resolution_rate`
  (точность связей по своему коду), чтобы внешние вызовы не занижали оценку;
  прежний `resolution_rate` сохранён для совместимости.
- Документация приведена к текущему состоянию: `memory_supersede` и
  `memory_mark_stale` доступны в MCP/CLI, `SCHEMA_VERSION = 6`.
- Scope-фильтр `tests` больше не ловит `protest_handler.py`/`contest.py`:
  шаблоны `LIKE` проверяют границы сегментов пути и экранируют `_`.
- Прямые запросы через `Database.conn` сериализуются с транзакциями, поэтому
  параллельные обработчики шагов не читают незавершённую транзакцию.
- Fast-path проверки изменений файлов сравнивает mtime точно, без допуска
  `1e-6`.

## [1.5.0] — 2026-12-17

### Added

- Профиль MCP `AIPLAT_TOOLS=graph`: только 10 инструментов графа кода и
  сведений о проекте (`code_find_symbol`, `code_definition`, `code_callers`,
  `code_callees`, `code_trace`, `code_dependencies`, `code_symbol_context`,
  `code_reindex`, `code_project_info`, `code_index_status`). В проекте без
  исходников он превращается в пустой профиль `none`, чтобы отдельный сервер
  `aiplat-graph` не занимал контекст модели. Инструкции профиля прямо
  предписывают начинать исследование кода с графа.
- В OpenCode граф можно подключить вторым сервером `aiplat-graph` с
  `codemode: false`: его инструменты видны модели напрямую (≈1,5 тыс. токенов
  схем на запрос), а память и задачи остаются в основном `aiplat` через Code
  Mode.

## [1.4.1] — 2026-12-16

### Added

- `code_find_symbol` дублирует список результатов под ключом `items` (алиас
  `symbols`). В живых сессиях агент в Code Mode читал `data.items`, получал
  `undefined` и молча терял результат 9 вызовов из 10 graph-вызовов.
- `code_symbol_context`, `code_callers`, `code_callees`, `code_trace` принимают
  путь к файлу без строки: возвращаются `candidates`-символы этого файла
  (`match="file"`), символ с именем файла (`TitlePage.tsx` → `TitlePage`) идёт
  первым, в ответе есть `file`, `candidates_total` и `hint`.
- `memory_get` принимает `id` как алиас `knowledge_id`. В живых сессиях
  агент 3 раза передал `id` и получил `Missing key: knowledge_id`.

### Fixed

- `task_complete` принимает не только JSON-объект в `result`: строка, список
  или число оборачиваются в `{"value": ...}`. В живой сессии `result`-строка
  давала `Invalid arguments: Expected object | null`.
- `task_step` так же принимает не-объект в `output`: строка, список или число
  оборачиваются в `{"value": ...}`. В живой сессии `output`-строка давала
  `Invalid arguments: Expected object | null`.

## [1.4.0] — 2026-12-15

### Added

- `task_get` — чтение задачи по id (алиас `task_status`); `task_list` —
  список задач проекта с фильтром по статусу. Агенты систематически вызывали
  эти имена, получали `Unknown tool` (17 ошибок из 20) и теряли проверку
  состояния задачи.
- Алиасы аргументов по фактическим ошибкам агентов: `code_symbol_context`
  принимает `symbol`/`name` вместо `symbol_id`; `memory_add` —
  `text`/`title` вместо `statement`; `memory_supersede` и
  `memory_mark_stale` — `id` вместо `knowledge_id`, `memory_supersede` —
  `text`/`title`; `task_create` — `title` вместо `goal`.

### Fixed

- Шаблон интеграции OpenCode: `instructions` указывает
  `~/.config/opencode/aiplat-rules.md`, а не относительный `aiplat-rules.md`.
  Относительный путь искался от каталога проекта и молча пропускался,
  поэтому глобальные правила не загружались и граф не вызывался.

## [1.3.1] — 2026-12-13

### Fixed

- `code_find_symbol` принимает `query` как алиас `name`. В реальной сессии
  агент дважды передал `query` и получил `name: Missing key` — попытка
  поиска по графу терялась.

## [1.3.0] — 2026-12-13

### Added

- Вызовы классифицируются как `exact`, `external` и `unresolved`:
  внешние импорты и builtins больше не выглядят дефектами индексации.
  `code_index_status` и `code_project_info` показывают
  `internal_resolution_rate`, `code_callees` — `summary` по видам,
  `code_callers` — `unresolved_references` (верхняя оценка ссылок по имени).
- Python: внешность определяется по импортам с учётом пакетов внутри
  source roots (`backend/app` против `from app.config import ...`).
- TypeScript/JavaScript: объявления в `node_modules` и lib-файлах
  помечаются `external`; это требует установленных зависимостей.
- `code_callers`, `code_callees`, `code_trace` принимают `symbol` — id,
  имя или `file:line`; при неоднозначности возвращаются кандидаты, а не
  угаданный символ.
- `code_find_symbol` при отсутствии точного совпадения ищет по токенам:
  `track card` и `track_card` находят `TrackCard`. Лимит `callers`/`callees`
  по умолчанию снижен с 50 до 20.
- TypeScript/React: связи `renders` (JSX-компонент → компонент) и `hook`
  (компонент → проектный `use*`), дедуплицированные по паре. Видны в
  `code_symbol_context` как `relations_out`/`relations_in`.
- Python: связь `route` от handler к объявленному пути для
  `FastAPI`/`APIRouter`/`Flask`/`Blueprint`; динамические пути пропускаются.
- `code_callers`/`code_callees`: opt-in `scope` (`all`/`prod`/`test`/`docs`)
  и счётчики `scopes` по всем областям; по умолчанию `all`.
  `unresolved_references` учитывает `scope`, `unresolved_scopes` показывает
  неразрешённые ссылки по областям — `scope=test` не даёт ложного
  «тесты не вызывают».

### Changed

- `resolution_rate` сохранён; `internal_resolution_rate` считается как
  `exact / (calls − external)`.
- После обновления нужен `code_reindex`: старые индексы не содержат
  `external`-рёбер, но продолжают работать.

## [1.2.0] — 2026-12-12

Релиз экономии токенов и надёжности MCP/плагина. Обратная совместимость
API сохранена; схема БД обновляется автоматически до версии 6.

### Added

- `code_index_status` и `code_project_info` принимают `full=true`; по
  умолчанию classpath и списки изменений отдаются кратко. На kinorio
  ответ статуса уменьшился с 4558 до 1750 символов.
- MCP-инструкции генерируются под профиль (`all`, `base`, `memory`) и не
  предлагают скрытые инструменты.
- Плагин OpenCode поддерживает `options.root`: путь проверяется, при
  недоступном каталоге плагин пишет ошибку в лог и не активируется.
- Плагин не теряет переиндексацию, пришедшую во время уже идущего прохода:
  после завершения запускается ровно один дополнительный проход.

### Changed

- `check_stale` не обходит `.git`, `node_modules`, `target`, не пишет
  `UPDATE index_meta` при совпадении флага и не хэширует файлы, у которых
  не изменились размер и `mtime`. На kinorio проверка ускорилась с 0.55 с
  до 0.022 с; на синтетических 3000 файлах — с 0.087 с до 0.042 с.
- `index_lock` работает и на Windows (`msvcrt`), а не только через `fcntl`.
- `code_files` хранит `mtime`; старые строки заполняются при первом
  сравнении, поэтому переиндексация после обновления не обязательна.

### Fixed

- Classpath: явный набор jar сохраняется в состоянии индекса и
  переиспользуется полной индексацией, пока не изменились build-файлы.
  Удалённый jar больше не передаётся дальше, а `classpath=[]` очищает
  сохранённый набор.
- MCP: доменные ошибки (`not_found`, `invalid_argument`, `invalid_state`,
  `forbidden`) остаются структурированным `ok=false`; неожиданные сбои и
  недоступный адаптер возвращаются с `isError=true`.
- Плагин: `options.root` пинит каталог проекта, а не каталог сессии.
- OpenCode-плагин: CLI-процессы запускаются без консольного окна на Windows
  (`windowsHide`), а карточка проекта обновляется на следующем промпте, а не
  после каждого aiplat-вызова.

## [1.1.0] — 2026-12-11

Релиз точности графа. Обратная совместимость API и форматов сохранена.

### Fixed

- Polyglot-индекс: проверка `stale` идёт по фактическим областям каждого
  адаптера, а не по объединению корней. Python src-layout больше не
  расширяется до корня при повторной индексации.
- TypeScript: `source_roots` / `--source` учитываются; `tsconfig.json`
  больше не считается исходным файлом.
- Python: базовые классы пишутся в `code_relations` как `extends`.
- Java/Android: `android.jar` подключается из `ANDROID_HOME` / SDK, а
  `classes.jar` — из Gradle-кэша AAR; вложенные build-файлы модулей
  учитываются при сборке classpath.
- Gradle-зависимости разворачиваются транзитивно по POM из локального кэша:
  compile/runtime, без test/provided/optional, с защитой от циклов и
  поддержкой KMP-варианта `-jvm`.
- Diagnostics сохраняются в `index_meta` сообщениями и видны в `status`.

### Changed

- `index_meta` хранит `scopes` и `requested_source_roots`; `status` отдаёт
  `source_roots`, `classpath` и `diagnostics_detail`.
- Polyglot-индекс объединяет `classpath` языковых адаптеров, а пустой корень
  нормализуется в `"."`.

## [1.0.2] — 2026-12-08

Документационный релиз. Функциональность пакета не менялась.

### Added

- Публичные отчёты `docs/analysis`: токены за 6–7 декабря, аудит вывода
  инструментов, A/B порога компакции 200k/400k, A/B на двух реальных задачах.
- Схемы C4 context, graph-flow и sequence компакции; обновлён генератор
  `docs/diagrams/generate.py`.
- Демо: `examples/demo`, GIF и asciinema-запись.
- Community: launch-тексты ru/en, правила обратной связи, шаблоны Issue,
  Discussion и Pull Request.

### Changed

- README и обзор архитектуры актуализированы.
- CI `Publish`: репозиторий передаётся явно, генерируется `SHA256SUMS`,
  артефакты релиза сверяются с PyPI.
- Версия `1.0.2`; функциональность пакета не менялась.

## [1.0.1] — 2026-12-07

### Added

- `aiplat --version`.
- Тесты самого плагина OpenCode в CI (локальный стаб `@opencode/plugin`).
- Workflow `Publish` для Trusted Publishing на PyPI и артефактов релиза.

### Fixed

- Публичные доки и sdist очищены от названий внутренних проектов, session id,
  имён тестов и задач.
- sdist больше не включает `node_modules`.
- README и release notes больше не предлагают несуществующий пакет на PyPI.

### Changed

- Версия `1.0.1`; функциональность не менялась.
- CI: actions запинены по SHA, Node 22, артефакты wheel/sdist.
- README и quickstart: установка из исходников до публикации на PyPI;
  явно указано, что плагин не входит в wheel.

## [1.0.0] — 2026-12-07

Первый публичный релиз. Дистрибутив на PyPI — `aiplat-core` (имя `aiplat`
занято сторонним пакетом), импорт и CLI — `aiplat`.

### Added

- Граф кода: Python, TypeScript/JavaScript, Java, Kotlin, polyglot.
- Kotlin-адаптер (`.kt`, `.kts`): классы, объекты, функции, свойства,
  `extends`/`import`, частичная индексация; эвристический разбор без компилятора.
- Память решений с provenance, устареванием и supersede.
- FTS5 trigram, морфология и синонимы в поиске памяти.
- Задачи: план, шаги, acceptance, результаты.
- Context pack и quality gate (`packUsable`).
- Hybrid-компакция: must-have + хвост диалога, режим по умолчанию.
- Журнал компакций `.aiplat/compaction_events.jsonl` (только метрики).
- MCP-сервер и CLI.
- Плагин OpenCode `aiplat-context`: карточка проекта, session journal,
  checkpoint, context pack, hybrid handoff.
- Готовая интеграция OpenCode: конфиг-шаблон, правила, агенты, `/review`,
  install-скрипт.
- Публичные доки ru/en, CONTRIBUTING, SECURITY, CI.
- Публикация `aiplat-core 1.0.0` на PyPI: https://pypi.org/project/aiplat-core/

### Fixed

- Анализ компакций: окно сопоставления события с записью расширено до 15 минут,
  длина fallback-summary берётся из `session_message` (раньше 0).
- `instructions.entry` в OpenCode 2.1.x: запись через локальный HTTP API,
  потому что `ctx.session.instructions` отсутствует в plugin-контексте.
- После fallback компакции непригодный pack больше не затирает карточку
  проекта в `instructions.entry`.
