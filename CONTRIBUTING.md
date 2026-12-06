# Contributing

Спасибо, что хотите помочь. Репозиторий развивается как локальный инструмент,
поэтому главный критерий — воспроизводимость и отсутствие магии.

## Окружение

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Плагин OpenCode живёт в `plugins/opencode/aiplat-context/`, интеграция — в `integrations/opencode/`.

## Правила

- один осмысленный коммит — одно изменение;
- новые языки добавляются адаптером с тем же JSON-контрактом
  (`docs/02-architecture.md`) и фикстурой в `tests/fixtures/`;
- изменения схемы `.aiplat/state.db` сопровождаются миграцией в `storage.py`;
- на баг — тест, который падает до фикса;
- никаких секретов, токенов и личных путей в коммитах.

## Проверки перед PR

```sh
.venv/bin/python -m pytest
.venv/bin/python scripts/eval_memory_search.py
```

Для плагина:

```sh
node --test global/plugins/aiplat-context/handoff.test.mjs
```

## Стиль

- Python 3.11+, type hints в публичных функциях;
- сообщения и документация — по-русски, идентификаторы — по-английски;
- без новых зависимостей ядра: `dependencies = []` в `pyproject.toml`.

## Лицензия

Отправляя PR, вы соглашаетесь, что вклад распространяется по Apache-2.0.
