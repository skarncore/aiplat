# Поиск памяти: FTS5 + морфология + синонимы

Дата: 2026-12-07. Закрывает вторую часть `task_redacted`.

## Проблема

Старый `memory_search`:

- резал запрос по пробелам и делал `statement LIKE '%токен%'` с **AND**;
- `LIKE` в SQLite регистрозависим для кириллицы, поэтому «тест» не находил
  «Тестирование»;
- не было морфологии и синонимов;
- ранжирование — только `confidence/created_at`, без релевантности.

## Решение

1. **FTS5 trigram** — подстрочный поиск, нечувствительный к регистру,
   работает для русских словоформ: «тест» → «тесты», «тестирование».
2. **Нормализация ё→е** при индексации и в запросе: «елка» = «ёлка».
3. **OR по токенам** + `bm25` — документ, где совпало больше слов, выше.
4. **Синонимы** — небольшой словарь расширяет запрос:
   `структура` → `каталог/директория/папка/layout/tree`.
5. **Fallback на LIKE** — если запрос короче 3 символов, FTS недоступен
   или запрос синтаксически некорректен.
6. **Триггеры** держат индекс в актуальном состоянии при insert/update/delete.

## Схема

Текущая `SCHEMA_VERSION = 6` (FTS-таблица и триггеры появились в v5).

```sql
CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    knowledge_id UNINDEXED,
    project_id   UNINDEXED,
    statement,
    kind,
    source_ref,
    decision_id,
    tokenize='trigram'
);
```

- `rowid` FTS совпадает с `rowid` `knowledge`;
- триггеры `knowledge_fts_ai/ad/au` обновляют индекс;
- при миграции с v4 на v5 индекс перестраивается из `knowledge`;
- если trigram недоступен, используется `unicode61 remove_diacritics 2`,
  иначе поиск падает на LIKE.

Запрос:

```sql
SELECT knowledge.*
FROM knowledge_fts
JOIN knowledge ON knowledge.rowid = knowledge_fts.rowid
WHERE knowledge_fts MATCH ?
  AND <фильтры проекта/kind/status/symbol/...>
ORDER BY bm25(knowledge_fts), confidence DESC, created_at DESC
LIMIT ?;
```

## Eval

`scripts/eval_memory_search.py`, 6 запросов, включая морфологию и синоним:

| Метрика | FTS | LIKE |
|---|---:|---:|
| recall | **1.00** | 0.00 |
| precision | **1.00** | 0.00 |

LIKE даёт 0 из-за регистрозависимости кириллицы: «тест» не совпадает
с «Тестирование».

## Ограничения

- синонимы статические, не семантические; словарь нужно расширять;
- trigram не заменяет embeddings: «машина» ↔ «автомобиль» без словаря
  не найдётся;
- запросы короче 3 символов идут через LIKE;
- FTS-индекс занимает место в БД, но перестраивается только при миграции.

## Расширение синонимов

`src/aiplat/memory.py` → `SYNONYMS`. Добавлять пары в нижнем регистре,
ё можно писать как е.

## Проверки

- `tests/test_memory_search.py` — морфология, ё, OR, синоним, fallback,
  обновление индекса, миграция;
- `tests/test_mcp_memory_management.py` — `memory_search` через MCP
  находит «структура» → «Каталоги репозитория»;
- `scripts/eval_memory_search.py` — сравнение с LIKE.
