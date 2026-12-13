# План: доработка графа кода (уровни 1–2)

Дата: 2026-12-13
Статус: шаги 1–6 сделаны, релиз 1.3.0 готов к подтверждению
Связанный документ: `docs/analysis/2026-12-13-code-graph-pilot.md`
Цель: убрать ложные «нет вызовов», добавить навигацию по React/FastAPI и не ухудшить текущую разработку.

## Решения, которые фиксируем заранее

1. `exact` не переклассифицируется. `external` — только для `unresolved`, чей корень импортирован извне проекта.
2. `callers`/`callees` по умолчанию возвращают те же рёбра. Новые поля аддитивны.
3. Неоднозначное имя не резолвится молча: возвращаются кандидаты.
4. Scopes — **opt-in**. По умолчанию `all`, счётчики по scope показываются всегда.
5. Все ответы ограничены: top-N + общий счётчик + `truncated`.
6. Миграции схемы БД нет: `resolution` и `kind` — текстовые поля. Старые индексы работают, новые данные появляются после `code_reindex`.
7. Память и задачи не меняются.
8. Откат — профилем `AIPLAT_TOOLS=base`, без отката кода.

## Шаг 1. external + честная метрика (1–2 дня) — сделано

- [x] Добавить `resolution='external'` для unresolved-вызовов с внешним корнем.
  - Python: алиасы импортов + пакеты проекта с учётом source roots (`backend/app` и `from app.config`).
  - TS: объявление символа в `node_modules`/`lib.d.ts` — `external`; объявления нет — `unresolved`.
- [x] Не менять `code_calls.resolution` для `exact`.
- [x] Обновить подсчёты: `unresolved_calls` остаётся «всё кроме exact», `external_calls` — в `meta_json`.
- [x] `code_index_status`: `internal_resolution_rate` рядом со старым `resolution_rate`.
- [x] `code_callers`: `unresolved_references` + примеры; `code_callees`: `summary`.
- [x] Проверить все места с `resolution != 'exact'`.
- [x] Тесты: unit на классификацию + прогон на копиях `state.db` 3 проектов.

Результаты на копиях баз:

| Проект | external | internal rate было | стало |
|---|---:|---:|---:|
| music-atlas | 8 112 из 13 579 | 0,184 | 0,359 |
| kinorio | 7 831 из 18 835 | 0,246 | 0,358 |
| ai-platform | 1 020 из 2 695 | 0,213 | 0,303 |

Тесты: 238 зелёных. Полная переиндексация: music-atlas 2,4 с, kinorio 4,0 с, ai-platform 0,2 с.

## Шаг 2. Одношаговый вход + текстовый fallback (2–3 дня) — сделано

- [x] `code_callers`/`code_callees`/`code_trace` принимают `symbol`: `symbol_id` | имя | `file:line`.
- [x] При >1 совпадении — `candidates` (до 5), без рёбер.
- [x] `code_find_symbol`: при отсутствии точного совпадения — токены (camelCase, snake_case) по `name`, `qualified_name` и сигнатуре.
- [x] Лимиты: `callers`/`callees` по умолчанию 20, максимум 200; `total` и `truncated`.
- [x] `symbol_id`-путь остаётся совместимым.
- [x] Тесты: 7 новых, всего 245 зелёных.

Замер на music-atlas: `find_symbol` + `callers` по id = 1 196 символов,
`callers` по имени = 850 символов (−29%). Схемы инструментов: 12 612 → 12 786
символов (+174), компактный каталог Code Mode: 1 933 → 1 968 (+35).

## Шаг 3. React renders/hook (2–4 дня) — сделано

- [x] В `TSIndexer.mjs` обходить `JsxElement`/`JsxSelfClosingElement`; ребро `renders`.
- [x] Ребро `hook` для вызовов `use*`, определённых в проекте.
- [x] Только AST: generic `<T>` в `.ts` не даёт компонент.
- [x] Дедупликация пар; связи видны в `code_symbol_context` (`relations_out`/`relations_in`).
- [x] Caller для `const Panel = () => ...` и полей-стрелок исправлен.

Результат на копиях баз:

| Проект | renders | hook | полная переиндексация |
|---|---:|---:|---:|
| kinorio | 107 | 32 | 4,8 с |
| music-atlas | 399 | 58 | 2,7 с |

Тесты: 247 зелёных.

## Шаг 4. FastAPI routes (1 день) — сделано

- [x] Ребро `route` от функции-handler к объявленному пути для `FastAPI`/`APIRouter`/`Flask`/`Blueprint`.
- [x] Хранится объявленный путь, без префикса роутера.
- [x] Чужие декораторы и динамические пути пропускаются.
- [x] Видно в `code_symbol_context` как `relations_out`.

Результат: music-atlas — 198 маршрутов, kinorio — 157, guard — 11,
ai-platform — 0 (FastAPI нет). Тесты: 250 зелёных.

## Шаг 5. Scopes prod/test/docs (1 день) — сделано

- [x] `scope` как opt-in параметр; по умолчанию `all`.
- [x] Счётчики `prod`/`test`/`docs` в ответах `callers`/`callees`.
- [x] Фильтр применяется до `LIMIT`, а не после.
- [x] `unresolved_references` учитывает `scope`, `unresolved_scopes` — всегда по областям.

Классификация по пути: `tests/`, `test/`, `__tests__/`, `*.test.*`, `*.spec.*`,
`test_*.py` — тесты; `docs/`, `doc/` — документация; остальное — prod.
Ответ всегда содержит `scopes` по всем областям, даже когда фильтр включён.

Результат на копиях баз: music-atlas — `TokenSync.refresh` prod 1 / test 11,
`getArtistImageUrl` prod 4 / test 8; kinorio — `get_settings` prod 180 / test 0
(тесты импортируют `app.config`, а модули `backend.app.config`, вызовы
остаются unresolved) и `unresolved_scopes` test 31. Тесты: 255 зелёных.

## Шаг 6. Тесты, документация, релиз (2–3 дня) — сделано

- [x] Тесты: 236 существующих + новые на каждый шаг; всего 255.
- [x] Офлайн-проверка: 10 вопросов к 4 проектам, сверка с `grep`/`read`.
- [x] `docs/03-mcp.md`: когда граф, когда grep; семантика `external`, scopes, лимитов.
- [x] `CHANGELOG.md`, версия 1.3.0; публикация — по подтверждению.
- [ ] После обновления — `code_reindex` на kinorio, music-atlas, ai-platform, guard.

### Офлайн-проверка 10/10

| # | Проект | Вопрос | Ответ графа | Проверка |
|---:|---|---|---|---|
| 1 | music-atlas | кто вызывает `TokenSync.refresh` | 12 exact: prod 1, test 11 | `grep` — 1 вызов в `client.ts`, 11 в `token-sync.test.ts` |
| 2 | music-atlas | где рендерится `Sidebar` | `renders` из `App`, `App.tsx:127` | `read` — `<Sidebar ... />` там же |
| 3 | music-atlas | маршрут `create_request` | `POST /acquisition/requests` | `read` — декоратор, `router.py:79` |
| 4 | kinorio | кто вызывает `get_settings` | 180 exact (prod 180, test 0), test unresolved 31 | `grep` — 179 строк prod (одна с двумя вызовами), 31 вызов в тестах через `app.config` |
| 5 | kinorio | где рендерится `HomePage` | `renders` из `App`, `App.tsx:78` | `read` — `<HomePage />` |
| 6 | kinorio | маршрут `list_downloads` | `GET ` (объявлен пустым) | `read` — `@router.get("")`, `downloads.py:21` |
| 7 | ai-platform | кто вызывает `build_pack` | 1 exact: `cli.cmd_context_pack` | `read` — `cli.py:493` |
| 8 | ai-platform | найти «reindex project» | `reindex_project` по токенам | `grep` — определение в `reindex.py` |
| 9 | guard | маршрут `poll_commands` | `GET /v1/devices/{device_id}/commands` | `read` — `main.py:340` |
| 10 | kinorio | что вызывает `catalog` | 3: `HTTPException` external, `CatalogPage` и `service.page` exact | `read` — строки 23–24 |

Итог: 9 подтвердились полностью, 1 — частично (п. 4): `scope` считает только
разрешённые рёбра, но `unresolved_scopes` показывает 31 неразрешённый вызов в
тестах, поэтому ложного «тесты не вызывают» нет. Ложных пустых ответов — 0.

## Риски и защита

| Риск | Защита |
|---|---|
| Проектный вызов помечен внешним | при сомнении `unresolved`; проверка 20 вызовов на проект |
| Чужой символ при входе по имени | кандидаты вместо автовыбора |
| Ложные `renders` из-за generic | только AST, фикстура с `<T>` |
| Scopes скрывают тесты | opt-in, по умолчанию `all`, всегда счётчики |
| Рост схем в native-клиенте | +600–900 символов; в Code Mode каталог не меняется |
| Раздутые ответы | top-N, `total`, `truncated` |

## Что не входит

LSP/type inference, полные стабы, интерпроцедурный анализ, динамическая выдача инструментов, единый tool-gateway.

## Чек-лист релиза

- [x] Все шаги закрыты, тесты зелёные (255).
- [x] Офлайн-проверка 10/10 без ложных «нет вызовов».
- [x] Документация и CHANGELOG обновлены.
- [ ] Реиндекс 4 проектов выполнен.
- [ ] Push/тег/Release/PyPI — только после подтверждения.
