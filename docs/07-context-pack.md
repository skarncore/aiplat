# Context pack: сборка рабочего контекста

**Статус:** реализовано, схема пакета v4 (не путать с SQLite schema v6).
**Задача:** не тащить всю историю чата, а собирать детерминированный пакет
рабочего состояния из aiplat.

---

## 1. Зачем

Одна длинная сессия удобна, но накапливает огромный контекст: в анализе за
30 дней медиана prompt — 382k токенов, максимум — 853k. Context pack — это
попытка оставить сессию одной, но ограничить активный контекст:

```
сессия
  ├─ работа
  ├─ checkpoint → context_items / context_checkpoints
  ├─ компакция
  └─ context pack → instructions → продолжение
```

Пакет не пересказывает чат. Он содержит **must-have**, решения, файлы,
символы, тесты и явные gaps.

![Sequence: context pack, плагин и компакция](diagrams/sequence-compaction.svg)

*Схема: от промпта до следующего запроса — карточка, journal, pack, гейт
`packUsable` и handoff.*

---

## 2. Схема v4

```sql
context_checkpoints(
  id, project_id, session_id, task_id, epoch,
  summary, state_json, token_estimate, source, created_at
)

context_items(
  id, project_id, session_id, checkpoint_id,
  kind, ref, summary, hash, created_at
)
```

`kind`: `file`, `symbol`, `decision`, `question`, `command`, `test`, `note`.

`context_items` — session journal: что читали/правили/искали. Пишется плагином
или вручную через CLI.

---

## 3. CLI

```sh
# session journal
aiplat context note --session <id> --kind file --ref src/app.py
aiplat context note --session <id> --kind symbol --ref pkg.App

# handoff перед компакцией
aiplat context checkpoint --session <id> --task <task_id> \
  --summary "перед компакцией" --state '{"next":"проверить тесты"}'

# сборка пакета
aiplat context pack --session <id> --task <task_id> --query "App" --budget 4000
```

`--file` и `--symbol` можно повторять. `--latest-task` берёт последнюю задачу
проекта; по умолчанию пакет собирается без задачи, чтобы не подмешивать
чужую.

---

## 4. Что внутри пакета

```json
{
  "must": {
    "project": {"language": "...", "coverage": 1.0, "resolution_rate": 0.22, "internal_resolution_rate": 0.85, "stale": false},
    "task": {"goal": "...", "acceptance": "...", "open_steps": [...]},
    "constraints": [...],
    "open_questions": [...]
  },
  "decisions": [{"id": "...", "decision_id": "D-001", "statement": "..."}],
  "files": [{"path": "src/app.py", "symbols": ["..."], "why": "query"}],
  "symbols": [{"id": "...", "file": "src/app.py", "lines": [1, 40], "why": "query"}],
  "tests": ["tests/test_app.py"],
  "notes": ["..."],
  "gaps": ["низкий internal_resolution_rate=0.22: связи неполные"],
  "budget": {"limit_tokens": 4000, "estimated_tokens": 2800, "dropped": 2},
  "quality": {"degraded": false, "reasons": []}
}
```

### Must-have

- задача, acceptance, открытые шаги;
- ограничения;
- последний результат задачи.

Must-have **не выкидывается**. Если он не влезает в бюджет, пакет пишет
`must_exceeds_budget` и не притворяется полным.

### Мягкие части

- решения;
- файлы и символы;
- тесты;
- заметки.

Они добавляются по приоритету `query > session > requested > file > caller/callee`.
При превышении бюджета — `dropped` и `dropped_refs`.

---

## 5. Ranking

Сейчас:

1. `query`: `code_find_symbol` + `memory.search` по запросу.
2. `session`: элементы journal.
3. `requested`: явные `--file`/`--symbol`.
4. `file`: символы файла.
5. `caller`/`callee`: 2 соседа на символ.

Пока нет embeddings и FTS; лексика + граф + journal. Это осознанно: сначала
детерминированный слой, потом семантика.

---

## 6. Eval на исторических сессиях

Скрипт: `scripts/eval_context_pack.py`.

Метод:

- берём сессии с `.aiplat/state.db`;
- делим `read/edit/write`-события на раннюю и позднюю половину;
- по ранним файлам строим пакет;
- смотрим, попали ли в пакет файлы, которые использовались позже.

Результаты (10 сессий, budget 4000):

| Горизонт | Mean recall | Min | Max |
|---|---:|---:|---:|
| следующие 3 файла | **58,3%** | 0% | 100% |
| все поздние файлы | **40,1%** | 3,3% | 100% |

Подробная таблица — `docs/analysis/2026-12-06-context-pack-eval.md`.

### Task-level eval

Скрипт `scripts/eval_task_context.py` проверяет 10 задач, где шаги ссылаются
на файлы: ранняя половина шагов — текущий контекст, поздняя — ground truth.

| Метрика | Результат |
|---|---:|
| Mean recall поздних файлов | **39,8%** |
| Must task сохранён | **10/10** |
| Acceptance сохранён | **10/10** |
| Бюджет | 4000 токенов |

Задачи без файлов в шагах в eval не попадают. Recall ниже, чем у сессий,
потому что поздние шаги часто уходят в новые файлы, не связанные с ранними
графом. Это ещё один аргумент за task-scoped handoff, а не «предсказание».

### Что это значит

- Пакет хорошо работает как **рабочее множество**: must-have, текущие файлы,
  решения, ближайшие соседи.
- Он **не предсказывает будущие файлы** длинной сессии. Две mega-сессии дают
  0% на следующем горизонте: после 13,5k сообщений следующие файлы уже про
  другую тему.
- Это не провал retrieval, а напоминание: сессия без границ — не одна задача.
- Eval — proxy. Для доказательства качества нужен task-level A/B и проверка
  тестов/acceptance.

---

## 7. Quality gate

Пакет возвращает `quality`:

```json
{"degraded": true, "reasons": ["must_exceeds_budget"]}
```

Причины: `must_exceeds_budget`, `task_missing`, `acceptance_missing`.

Плагин на `compaction`:

1. Собирает пакет с бюджетом 4000.
2. Если `quality.degraded`, пробует 8000.
3. Если и там degraded — **подменяет summary компакции**
   детерминированным handoff: задача, acceptance, открытые шаги, решения,
   файлы, символы, gaps. Так must-have не теряется.
4. В остальных случаях оставляет обычную summary модели, но сохраняет
   checkpoint и подставляет pack после компакции.

Дополнительные условия качества:

- после handoff `task_status`/`task_recover` отрабатывают;
- код перечитывается с диска по `file:line`;
- тесты/acceptance проходят;
- `gaps` не содержат критичных пропусков.

---

## 7.1. Живой тест compaction

Проверено на временной сессии `/tmp` (не на рабочем проекте):

1. Создан временный проект, задача `task_redacted`, решение `D-100`.
2. Плагин на `compaction` записал checkpoint:
   - task и acceptance сохранены;
   - решение `D-100` в пакете;
   - `quality.degraded=false`.
3. После добавления `context note` для файла и теста повторная компакция
   записала пакет с `app/core.py` и `tests/test_core.py`.
4. В `instructions.entry` сессии появился `aiplat context pack` с задачей,
   acceptance, решением, файлом, символом и тестом.

Важно: модель summary упёрлась в free-limit, поэтому **содержание
модельной summary** не проверено. Hook, checkpoint и подстановка пакета
сработали; degraded-ветка (подмена summary) ещё требует отдельного теста.

## 7.2. project-a: реальная компакция

Проверено на существующей сессии `project-a MVP` (16 553 сообщения,
19 компакций, контекст ~747k токенов).

Перед запуском вручную сохранён checkpoint `ckpt_61d5c78d6f30`.

Результат компакции:

- summary **9531 символ**;
- структура: `Objective`, `Requirements`, `Decisions`, `Work State`,
  `Completed/Active/Blocked`, `Next Move`, `Relevant Files`,
  `Important Context`;
- в summary есть текущая цель, ограничения, решения, следующий шаг и
  ключевые файлы/сервисы;
- модельная summary получилась содержательной.

Но:

- нового checkpoint от плагина нет;
- `instructions.entry` содержит обычный `brief`, а не `context pack`;
- session journal для этой сессии пуст.

Причина: сессия создана **до** обновления плагина. Hook/ journal
зарегистрировались для новых сессий; старая сессия продолжила работать со
старым экземпляром плагина.

**Решение без новой сессии:** `POST /api/location/reload`.

```sh
opencode api post /api/location/reload
```

Команда пересобирает все загруженные локации; сессии продолжаются со свежими
сервисами на следующей границе шага. Новую сессию открывать не нужно. После
reload плагин `aiplat.context` снова виден в `opencode plugin list`, а
`project-a` — в списке локаций. Следующий prompt/read/compaction уже использует
новый код.

Вывод: **встроенная компакция OpenCode уже даёт хорошую структурированную
summary**. Ценность aiplat pack — детерминированные task/acceptance/решения
и защита на случай degraded summary, а не замена модельной summary.

## 7.3. OpenCode 2.1.x: `instructions.entry` через HTTP

Проверка 2026-12-07 показала: в OpenCode 2.1.4 у Promise-плагина нет
`ctx.session.instructions` (хотя метод описан в документации). Поэтому
`writeEntry` падал молча, entry не обновлялся, а `context`-hook видел в
системных инструкциях старый блок `aiplat` и не подставлял свежий brief/pack.

Диагностика:

- `prompt`-hook срабатывает: `sessionID` приходит, `putBrief` доходит до конца;
- ошибка: `undefined is not an object (evaluating 'ctx.session.instructions.entry')`;
- `Object.keys(ctx.session)` содержит `hook, list, create, get, ...`, но не
  `instructions`; `ctx.experimental` содержит только `terminal`;
- запись через `PUT /api/experimental/session/{id}/instructions/entries/aiplat`
  работает (Basic auth `opencode:<password>` из `service.json`).

Исправление в плагине: сначала пробуем `ctx.session.instructions.entry.put`,
затем — локальный HTTP API. `service.json` читается из
`$XDG_STATE_HOME/opencode` или `~/.local/state/opencode`, кэш 60 с. Если
сервис-файла нет, остаётся `context`-hook. Live-проверка: новая сессия после
prompt получила entry `aiplat` (142 символа, brief пустого проекта).

Обновление 2026-12-07: в OpenCode **2.4.5** API появился. Probe-плагин
показал в `ctx.session`: `instructions` → `entry` (`list`, `put`, `remove`).
Плагин использует нативный путь; HTTP остаётся fallback для 2.1.x.
Одноразовая сессия на 2.4.5 получила entry `aiplat` без HTTP-запросов к
`/instructions/entries`, то есть сработал штатный API.

## 8. Ограничения

- Плагин уже пишет journal при `read/edit/write/patch` и делает checkpoint на
  hook `compaction`, включая quality gate; live-проверка compaction ещё не
  проводилась.
- Нет embeddings/FTS; query — только точное имя/подстрока.
- Граф unresolved 75–85%; пакет показывает это в `gaps`, но не чинит.
- Eval не измеряет успех задачи, только recall файлов.
- Нет task-level replay: сессии OpenCode не связаны с aiplat-задачами.
- `context_items` не хранят содержимое файлов — только ссылки/hash.
- `build_pack` отбрасывает отсутствующие файлы и пишет gap «устаревший journal»,
  поэтому удалённые probe/файлы не попадают в новый пакет.

---

## 9. Следующие шаги

1. ~~Плагин: `tool.execute.after` → `context note`~~ — сделано для `read/edit/write/patch`.
2. ~~Hook `compaction`: checkpoint до, pack после~~ — сделано; нужен live-тест.
3. ~~Task-level A/B: 10 задач с acceptance, full context vs pack~~ — сделано,
   см. `docs/analysis/handoff-ab-report.md`.
4. Уровень 2: fork длинной сессии, full history vs summary+pack.
5. Query-aware ranking: FTS5/trigram, затем embeddings.
6. Quality gate в плагине: не компактить без must-have.

Результат уровня 1 (10 задач): acceptance 10/10 в обеих ветках,
`cache_read` −65,7% (медиана −58%), `prompt_total` −64,1%,
pack ниже baseline в 9 из 10 задач.

---

## 10. Режимы компакции

Плагин поддерживает `compaction_mode`:

| Режим | Поведение |
|---|---|
| `model` (default) | модельная summary; при degraded pack подменяется детерминированным handoff |
| `deterministic` | если pack проходит положительный гейт — детерминированный handoff, иначе модельная summary |
| `hybrid` | то же + последние 3 сообщения пользователя |

Переопределение на проект: `.aiplat/compaction.json` → `{"mode":"hybrid"}`.

Положительный гейт `packUsable`: pack не degraded, есть задача **или**
≥3 файлов / ≥2 решений, и ≥300 токенов. Это защищает от пустого pack
(как было у project-a до backfill).

E2E-проверка (временная сессия): pack 361 токен, summary начинается с
`aiplat compaction handoff` и содержит задачу, acceptance, 5 решений,
6 файлов и хвост последнего сообщения пользователя.

---

## 11. Ссылки

- `scripts/eval_context_pack.py` — eval.
- `scripts/eval_handoff_ab.py` — A/B harness (full context vs pack).
- `scripts/eval_handoff_summary.py` — сводка и гейты A/B.
- внутренний harness для level 2 (не публикуется: содержит данные реальных проектов).
- `scripts/backfill_context_journal.py` — восстановление journal из истории инструментов.
- `docs/analysis/2026-12-06-context-pack-eval.md` — результаты.
- `docs/analysis/handoff-ab-protocol.md` — протокол A/B.
- `docs/analysis/handoff-ab-report.md` — итог A/B уровня 1.
- `docs/06-current-state.md` — текущее состояние платформы.
