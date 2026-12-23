# A/B протокол: граф кода включён vs выключен

Дата: 2026-12-23.
Связанные документы: `2026-12-13-code-graph-pilot.md` (пилот без A/B),
`2026-12-23-code-graph-weekly.md` (наблюдение из `opencode.db`).
Скрипт: `scripts/eval_graph_ab.py`.

## 1. Гипотеза

На задачах, где нужно найти символ, его вызовы или изменить поведение через
несколько модулей, инструменты графа кода:

- **не ухудшают качество** (acceptance-тест проходит не реже, чем без графа);
- **снижают объём и число шагов**: меньше `prompt_total` / `input` (и/или
  меньше шагов и `read`/`grep`/`shell` на задачу);
- **снижают число повторных чтений** одного файла.

Если граф не даёт выигрыша ни по качеству, ни по объёму — это тоже
результат: значит, для таких задач достаточно `grep`/`read`, и граф стоит
держать только для impact-анализа.

## 2. Условия

Одинаковые: модель (`opencode-go/deepseek-v4.1-flash`, variant `high`),
агент (`build`), версия OpenCode (2.6.7), глобальные правила и плагин,
prompt, задача, репозиторий, таймаут, число прогонов.

Отличается только доступность инструментов графа через project-config
`opencode.jsonc` в изолированном worktree:

| Условие | Сервер `aiplat` | Сервер `aiplat-graph` |
|---|---|---|
| `graph` | `AIPLAT_TOOLS=all` | включён, `codemode: false`, `AIPLAT_TOOLS=graph` |
| `base` | `AIPLAT_TOOLS=base` (память, задачи, `code_project_info`, `code_index_status`) | `disabled: true` |

В `base` недоступны `code_find_symbol`, `code_symbol_context`, `code_callers`,
`code_callees`, `code_trace`, `code_definition`, `code_dependencies`,
`code_reindex`; остаётся `grep`/`read`/`shell` как обычно.

Границы чистоты: глобальные правила `aiplat-rules.md` в обеих ветках одни
и те же (в `base` они упоминают граф, которого нет — модель увидит, что
инструменты недоступны). Это осознанно: сравниваем «как есть сейчас» с
«граф выключен», а не два разных набора инструкций.

## 3. Изоляция

| Что | Как |
|---|---|
| Репозиторий | синтетический `base` в temp-каталоге, `git init` + commit |
| Прогон | `git worktree add --detach` внутри temp root |
| Конфиг | project `opencode.jsonc` только в worktree |
| Индекс aiplat | `.aiplat/state.db` создаётся автоматически в worktree, наружу не выходит |
| Сессия OpenCode | временная, привязана к worktree, удаляется после прогона |
| Acceptance | pytest только в worktree |
| Очистка | `finally`: сессия, worktree, temp root, записи worktree в `opencode.db` |
| Реальный проект | не изменяется; `_assert_isolated` проверяет путь |

## 4. Манифест: 5 задач

Синтетический магазин `shop`: `money.py`, `pricing.py`, `coupons.py`,
`orders.py`, `reports.py`, `api.py`, `notify.py`, `docs/SPEC.md`.

| id | задача | что проверяет acceptance |
|---|---|---|
| task01 | Исправить скидку: `discount` — доля 0..1, `price*(1-discount)` | `final_price`, `order_total`, `discount_savings` |
| task02 | Сделать `validate_coupon` регистронезависимой и с ровно 4 цифрами | `validate_coupon`, `create_order`, `handle_checkout` |
| task03 | Переименовать `apply_tax` → `with_tax` во всех импортах и вызовах | импорт нового имени, отсутствие старого, `price_label` |
| task04 | Добавить `tax_rate` в `final_price`/`order_total`/`handle_quote` | сквозной `tax_rate` в расчётах и API |
| task05 | Добавить `max_total` в `summarize_orders` | отчёт по заказам, пустой список |

Задачи 01 и 04 — «поменять поведение через вызовы», 02 и 05 — правка в
модуле с проверкой через API/отчёт, 03 — переименование с поиском всех
вызовов. Тесты лежат в `tests/test_taskNN.py` и не меняются.

Порядок условий чередуется по задачам (`auto`) или переворачивается
(`reversed`); при `--repeat 2` каждая пара повторяется.

## 5. Метрики одного прогона

ISO время работы, acceptance (returncode pytest), запасные метрики из
`opencode.db` (read-only):

```json
{
  "task": "task01",
  "condition": "graph",
  "accepted": true,
  "seconds": 42.1,
  "tokens": {
    "input": 0,
    "output": 0,
    "reasoning": 0,
    "cache_read": 0,
    "cache_write": 0,
    "prompt_total": 0
  },
  "assistant_messages": 0,
  "tool_calls": 0,
  "tools": {"read": 0, "grep": 0, "shell": 0, "edit": 0, "aiplat-graph_code_find_symbol": 0},
  "graph_calls": 0,
  "graph_errors": 0
}
```

`prompt_total = input + cache_read + cache_write` — главная метрика объёма,
как в A/B handoff/compaction (cache read доминирует в длинных сессиях).
Дополнительно считаем `assistant_messages` (шаги), число tool-вызовов и
`read`/`grep`/`shell` — объясняют, за счёт чего разница.

## 6. Гейты

```text
quality_gate = accepted_graph >= accepted_base
                 и ни один прогон graph не упал по таймауту/ошибке инструмента
volume_gate  = prompt_total_graph <= prompt_total_base
                 или steps_graph <= steps_base
```

Вывод формулируем по парам (задача × повтор), считая средние по условию,
и обязательно показываем разброс: при 10–20 прогонах это пилот, а не
статистическая значимость.

## 7. Запуск

```bash
# только план и проверка фикстуры, без вызовов модели
.venv/bin/python scripts/eval_graph_ab.py --dry-run

# пилот: 5 задач × 2 условия
.venv/bin/python scripts/eval_graph_ab.py --repeat 1

# с повторами и записью результатов/сводки
.venv/bin/python scripts/eval_graph_ab.py --repeat 2 \
  --out docs/analysis/graph-ab-results.json \
  --summary docs/analysis/graph-ab-results.md
```

Скрипт печатает таблицу по прогонам и итог: acceptance, средние
`prompt_total`, `input`, шаги, `read`/`grep`/`shell`, `graph_calls`.

## 8. Ограничения

- Синтетический репозиторий мал; граф может давать больший выигрыш на
  больших реальных кодовых базах и меньший — на маленьких.
- Задачи с `grep`-тривиальными именами могут не показать разницы.
- Одна модель и один агент; результат не переносится автоматически на
  другие модели.
- Acceptance проверяет поведение, а не «красоту» решения; ревью-качество
  оценивается отдельно журналом (`подтвердилось`/`частично`/`соврало`).
- `graph` доступен также через `execute` (Code Mode), поэтому в `base`
  профиль MCP `aiplat` тоже переключён на `base`.
