# A/B протокол: full context vs context pack

Дата: 2026-12-06.

## Гипотеза

`summary + context pack` не хуже `full context` по acceptance и тестам
при меньшем объёме `cache_read` / `prompt_total`.

## Что именно измеряем

Перерасход в этом проекте — это **cache read**, а не output.
За 30 дней cache read = 98,56% всего prompt, output+reasoning — 0,19%.
Поэтому главные метрики объёма:

| Роль | Метрика | Зачем |
|---|---|---|
| Главный объём | `cache_read`, `prompt_total` | здесь перерасход |
| Качество | acceptance, тесты, rework | handoff не должен ломать задачу |
| Нормализация | `cache_read / assistant_message` | сравнение сессий разной длины |
| Свежий ввод | `input` | не прячет ли pack рост нового контекста |
| Генерация | `output + reasoning` | стоимость самой работы |
| Накладные | `pack_tokens` | цена handoff |
| Диагностика | cache hit rate, tool output | объясняет динамику |

## Два уровня

### Уровень 1 — полезность pack (дёшево)

Синтетический изолированный репозиторий, одинаковый для обеих веток:

- **baseline**: задача + репозиторий + инструменты, без pack;
- **pack**: то же + `context pack` в `instructions.entry`.

Разница только в стартовом контексте. Инструменты, модель, агент,
timeout, права — одинаковые.

### Уровень 2 — реальный handoff (дорого, позже)

Fork длинной сессии на середине задачи:

- **A**: продолжаем с полной историей;
- **B**: компактим и подставляем summary + pack.

Проверяет потерю качества именно при сжатии истории.

Уровень 2 делаем только если уровень 1 не провалился.

## Изоляция

| Что | Как |
|---|---|
| Репозиторий | `git worktree` от фиксированного `HEAD` в temp-каталоге |
| Изменения | только в worktree; реальный checkout не трогаем |
| `.aiplat/state.db` | отдельная временная БД на прогон |
| Память/задачи | seed во временную БД |
| OpenCode-сессии | временные, `location.directory=worktree`, удаляются после |
| Команды | acceptance только в worktree |
| Секреты | в базе нет `.env`/PII; содержимое не логируем |
| Очистка | `finally`: worktree + temp root |

## Манифест (10 задач уровня 1)

Все задачи — на одном синтетическом репозитории `base`:

- `app/core.py` — намеренно неверные/неполные реализации;
- `docs/DECISIONS.md` — 10 решений D-001..D-010 (доступны обеим веткам);
- `tests/test_taskNN.py` — acceptance-тест на задачу.

| id | решение | суть |
|---|---|---|
| task01 | D-001 | `add` — сложение, не вычитание |
| task02 | D-002 | `slugify` с транслитерацией |
| task03 | D-003 | `parse_date` ISO + DD.MM.YYYY |
| task04 | D-004 | рекурсивный `merge_config` без мутации |
| task05 | D-005 | `paginate` 1-based + clamp |
| task06 | D-006 | `normalize_phone` → `+7 (...)` |
| task07 | D-007 | стабильная `sort_items` |
| task08 | D-008 | усилить `validate_email` |
| task09 | D-009 | TTL `cache_get` |
| task10 | D-010 | `format_bytes` KiB/MiB/GiB |

Порядок веток чередуется по задачам (baseline→pack / pack→baseline),
чтобы время и прогрев кэша не давали систематического перекоса.

## Метрики одного прогона

```json
{
  "cache_read": 0,
  "prompt_total": 0,
  "input": 0,
  "cache_write": 0,
  "output": 0,
  "reasoning": 0,
  "assistant_messages": 0,
  "cache_read_per_message": 0,
  "pack_tokens": 0,
  "seconds": 0,
  "accepted": false
}
```

Источник токенов — `opencode.db` (`session_v2`), read-only.

## Гейты

```text
quality_gate = acceptance_pack >= acceptance_baseline and acceptance_pack == runs
volume_gate  = cache_read_pack <= cache_read_baseline
               and prompt_total_pack < prompt_total_baseline
```

Включать авто-компакцию можно только при `quality_gate && volume_gate`.

## Ограничения

- 10 задач — пилот, не статистическая значимость.
- Уровень 1 не проверяет потерю при компакции.
- Синтетический репозиторий мал: pack даёт мало преимущества в навигации,
  зато чисто измеряет накладные и объём.
- Стохастичность модели: 1 прогон на ветку — сигнал, не доказательство;
  для решения повторить пары в обратном порядке.
- Free-limit провайдера ломает прогон (429).

## Артефакты

```
scripts/eval_handoff_ab.py        # harness
scripts/eval_handoff_summary.py   # сводка + гейты
docs/analysis/handoff-ab-results.md (агрегаты)
```
