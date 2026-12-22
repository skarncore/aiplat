# Публикация и монетизация

[English](en/11-publishing.md) | Русский

Дата: 2026-12-12.

## 1. Перед публикацией

### Обязательное

- [x] **LICENSE.** Выбран Apache-2.0: патентная оговорка и явная передача прав; MIT проще, но не даёт её.
- [x] **README** с ценностью, quickstart, фичами, замерами и ограничениями.
- [x] **CONTRIBUTING.md**, **SECURITY.md**, **CHANGELOG.md**, **NOTICE**.
- [x] **CI**: pytest (3.11–3.13), `npm ci` для TS-индексатора и
      `node --test` для плагина OpenCode.
- [x] **Секреты**: `gitleaks 8.30.1` по 68 коммитам — 0 находок.
      `.env`, `.aiplat/state.db`, `*.db`, логи и токены не отслеживаются.
- [x] **Личные пути**: в рабочем дереве и истории заменены на `$HOME`;
      история переписана `git filter-repo`, вхождений нет.
- [x] **Проверка чистоты**: `git status` чист, `.env`/`*.db` не отслеживаются.

### Структура репозитория

Один публичный репозиторий `aiplat` (монорепо):

- `src/aiplat/` — ядро: CLI, MCP, граф, память, задачи;
- `plugins/opencode/aiplat-context/` — плагин OpenCode;
- `integrations/opencode/` — конфиг-шаблон, правила, агенты, install-скрипт;
- `docs/` — документация ru/en.

PyPI-дистрибутив называется `aiplat-core`: имя `aiplat` на PyPI занято
сторонним пакетом с 2018 года. Импорт и CLI остаются `aiplat`.

### Packaging

- [x] **Индексаторы в wheel.** `JavaIndexer.java` перенесён в
  `src/aiplat/java/`, `TSIndexer.mjs` — в `src/aiplat/codeintel/ts/`;
  `package-data` включает `java/*.java` и `codeintel/ts/*.mjs`, в wheel
  попадают LICENSE и NOTICE. TypeScript-адаптеру для работы нужен
  `typescript` в `node_modules` проекта или `npm i -g typescript`.
- [x] **Имя на PyPI**: `aiplat` занято, публикуем `aiplat-core`;
- `pipx install "aiplat-core[mcp]"` и `aiplat` CLI;
- `python -m aiplat.mcp_server` как MCP entrypoint;
- [x] wheel + sdist собраны (`aiplat_core-1.2.0`) и приложены к релизу;
- [x] версия `1.2.0`, тег `v1.2.0`, GitHub Release опубликован;
- [x] smoke-test установки wheel и sdist в чистом venv.

### PyPI: опубликовано

Пакет `aiplat-core 1.2.0` опубликован:
https://pypi.org/project/aiplat-core/ (Trusted Publishing, OIDC).
Проверено: `pipx install "aiplat-core[mcp]"` → `aiplat 1.2.0`.
Релиз 1.2.0 — экономия токенов и надёжность MCP/плагина: компактный
`code_index_status` с `full=true`, `mtime`-fast-path, сохранение classpath,
Windows-lock, профильные инструкции, валидация `options.root` и `windowsHide`.

Предыдущий релиз 1.1.0 — точность графа: scopes по адаптерам, TypeScript
`source_roots`, Python `extends`, Android SDK/Gradle AAR, транзитивные
Gradle POM и diagnostics в `index_meta`.

Workflow `.github/workflows/publish.yml` публикует по OIDC, без секретов.
Для следующего релиза:

1. Обновить версию и CHANGELOG, поставить тег.
2. Опубликовать GitHub Release — workflow приложит артефакты и выложит на PyPI.
3. Проверить установку в чистом окружении.

Ассеты интеграции OpenCode входят в wheel: `aiplat opencode install`
ставит конфиг, правила, агентов, команды и плагин из pipx/PyPI. Из исходников
то же делает `integrations/opencode/install.sh`.

### README (структура)

1. Одна фраза: что это и кому.
2. Проблема: длинные сессии теряют контекст, токены дорожают.
3. Фичи: граф кода, память, задачи, context pack, hybrid handoff.
4. Замеры (ниже).
5. Quickstart (ссылка на `docs/09-quickstart.md`).
6. Архитектура и ограничения.
7. Лицензия.

## 2. Замеры для README

Наши внутренние замеры (не универсальная гарантия):

| Метрика | Результат |
|---|---|
| 30 дней, все сессии | 10,82 млрд токенов, 98,56% — cache read |
| Context pack A/B, 10 задач | acceptance 20/20, cache_read −65,7%, prompt_total −64,1% |
| Hybrid A/B, 5 задач × 2 | acceptance 10/10, total −40,5%, cache −39,8%, время −49,3% |
| Поиск памяти | recall 1.0 против 0.0 у LIKE |
| Тесты | 304 |

Формулировка: «на наших задачах и сессиях», с указанием ограничений.

## 3. Монетизация

### Что реально можно продавать

Локальный CLI сам по себе монетизируется плохо. Ценность — в командной
и корпоративной обвязке:

| Модель | Что продаём |
|---|---|
| Open-core | бесплатное ядро; платные team/cloud-функции |
| SaaS | общая память, дашборды, аналитика токенов, SSO, audit, retention |
| Enterprise | on-prem, политики, поддержка, SLA, интеграции |
| Support/consulting | внедрение, обучение, аудит контекста и токенов |
| Sponsorship | GitHub Sponsors, гранты, корпоративные спонсоры |

### Платные фичи-кандидаты

- общая память и граф на команду/несколько репозиториев;
- аналитика токенов и кэша по сессиям/задачам;
- политики: что можно индексировать, что нельзя;
- audit log и роли;
- hosted MCP/облачный индекс;
- интеграции с Jira/Linear/GitHub;
- приватные модели/эмбеддинги.

### ICP

- команды, которые уже используют AI-агентов на больших репозиториях;
- боль с токенами/кэшем и потерей контекста;
- несколько языков и монорепо;
- требования к приватности (локальный/on-prem).

### Честная оценка

- конкуренты: OpenCode, Claude Code, GitHub Copilot, Cursor, Sourcegraph;
- локальный инструмент легко скопировать, защита — в данных, интеграциях
  и доверии;
- сначала лучше набрать пользователей и кейсы, потом продавать;
- не обещать «экономию 40%» как гарантию — это наши замеры.

### План запуска

1. Публичный репозиторий + Apache-2.0 + README с замерами.
2. Демо (asciinema/GIF) и 2–3 кейса.
3. PyPI + `pipx install`.
4. GitHub Actions + релизы.
5. Собрать 10–20 пользователей, метрики, обратную связь.
6. Только потом — платные team-функции.
