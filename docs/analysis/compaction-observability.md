# Наблюдаемость компакций

Дата: 2026-12-07. Включён режим `compaction_mode: "hybrid"`.

Статус проверки: реальных компакций после обновления плагина ещё не было
(`compaction_events.jsonl` отсутствует во всех проектах). Как только они
появятся, запускать `scripts/analyze_compaction_events.py --root <проект>`.
Запись entry теперь идёт через HTTP API: см. `07-context-pack.md`, раздел 7.3.

## Что пишется

После каждой реальной компакции плагин `aiplat-context` добавляет строку в:

```
<project>/.aiplat/compaction_events.jsonl
```

Поля:

| Поле | Смысл |
|---|---|
| `at` | время события, ms |
| `session_id` | OpenCode-сессия |
| `checkpoint_id` | id checkpoint в aiplat |
| `mode` | `model` / `deterministic` / `hybrid` |
| `reason` | `auto` / `manual` / `compaction` |
| `task_id` | активная задача aiplat |
| `pack_tokens` | размер context pack |
| `files`, `decisions`, `symbols` | сколько попало в pack |
| `degraded` | флаг quality.degraded |
| `quality_reasons` | причины degraded |
| `fallback` | почему не стали подменять summary (`degraded`, `tiny_pack`, ...) |
| `summary_chars` | длина итоговой summary |

**Не пишется:** текст summary, содержимое файлов, промпты, секреты.
Только метрики.

Дополнительно режим и `summary_chars` сохраняются в `state` checkpoint
в `.aiplat/state.db`.

## Как анализировать

```sh
.venv/bin/python scripts/analyze_compaction_events.py \
  --root ~/projects/project-a \
  --markdown docs/analysis/project-a-compactions.md
```

Скрипт:

- читает JSONL;
- сопоставляет событие с сообщением `type='compaction'` в `opencode.db`
  по `session_id` и времени;
- считает по режимам: количество, fallback, pack tokens, summary chars,
  токены компакции, суммарную стоимость.

## Что можно проверить на реальных сессиях

1. **Доля fallback.** Если `fallback` часто непустой — pack слабый,
   hybrid деградирует в модель. Это первый сигнал.
2. **Размер pack.** Медиана и p90 `pack_tokens`. Если pack маленький,
   handoff будет бедным.
3. **Длина summary.** `summary_chars` для hybrid должна быть заметно
   меньше модельной.
4. **Токены компакции.** `input + cache_read + cache_write` из сообщения
   компакции: hybrid должен быть дешевле.
5. **Сессионные метрики до/после.** По `opencode.db`:
   - `cache_read` на assistant-сообщение;
   - p50/p90 prompt;
   - число компакций на сессию.
6. **Качество задач.** По `aiplat` tasks: acceptance, rework, число шагов.

## Ограничения анализа

- реальные сессии не A/B: набор задач и прогрев кэша меняются;
- сравнивать лучше нормализованно (на сообщение/задачу), а не абсолюты;
- `hybrid` может увеличить tool calls — это видно по `session_part`;
- если `pack` пустой, hybrid честно падает в модель — это не регрессия,
  а работающий гейт.

## Проверка логирования

E2E: сессия → первый ход → `POST /compact` → второй ход.
Результат: `compaction_events.jsonl` содержит `mode=hybrid`,
`pack_tokens=392`, `files=6`, `decisions=6`, `summary_chars=1069`,
`checkpoint_id=ckpt_...`, статус компакции `completed`.

Важно: если компактить сессию без истории, OpenCode вернёт
`compaction.unavailable: Nothing to compact yet` — это нормально,
событие не пишется.
