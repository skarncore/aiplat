# Changelog

Формат — [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/),
версии — [SemVer](https://semver.org/lang/ru/).

## [1.0.1] — 2026-12-07

### Fixed

- Публичные доки и sdist очищены от названий внутренних проектов, session id,
  имён тестов и задач.
- sdist больше не включает `node_modules`.

### Changed

- Версия `1.0.1`; функциональность не менялась.

## [Unreleased]

### Added

- `aiplat --version`.
- Тесты самого плагина OpenCode в CI (локальный стаб `@opencode/plugin`).
- Workflow `Publish` для Trusted Publishing на PyPI и артефактов релиза.
- Публикация `aiplat-core 1.0.0` на PyPI: https://pypi.org/project/aiplat-core/

### Changed

- CI: actions запинены по SHA, Node 22, артефакты wheel/sdist.
- README и quickstart: установка из исходников до публикации на PyPI;
  явно указано, что плагин не входит в wheel.

### Fixed

- README и release notes больше не предлагают несуществующий пакет на PyPI.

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

### Fixed

- Анализ компакций: окно сопоставления события с записью расширено до 15 минут,
  длина fallback-summary берётся из `session_message` (раньше 0).
- `instructions.entry` в OpenCode 2.1.x: запись через локальный HTTP API,
  потому что `ctx.session.instructions` отсутствует в plugin-контексте.
- После fallback компакции непригодный pack больше не затирает карточку
  проекта в `instructions.entry`.
