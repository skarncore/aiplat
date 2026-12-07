# Текст для первых пользователей

[English](launch.en.md) | Русский

Черновики для анонса. Не публиковать без адаптации под площадку и без
проверки, что правила сообщества разрешают self-promotion.

## Короткий вариант (Telegram / X / Mastodon)

> Сделал aiplat — локальный слой контекста для AI-агентов: граф кода, память
> решений, задачи и context pack. На длинных сессиях 98,56% токенов уходило
> в cache read; context pack снизил его на ~66% на наших задачах без падения
> acceptance.
>
> Ставится так: `pipx install "aiplat-core[mcp]"`.
> Работает с OpenCode и любым MCP-клиентом; плагин — из исходников.
> Демо: https://github.com/skarncore/aiplat#demo
> Кейсы: https://github.com/skarncore/aiplat/tree/main/docs/cases
>
> Интересны реальные кейсы и баги: https://github.com/skarncore/aiplat/discussions

## Длинный вариант (Reddit / OpenCode / Habr)

**Проблема.** В долгих сессиях агент тратит почти всё на повторное чтение
контекста. По нашим 30 дням: 10,82 млрд токенов, 98,56% — cache read,
медиана prompt 382k. Компакция пересказывает всё заново и тоже стоит денег.

**Что сделал.** aiplat хранит рабочее состояние вне чата:

- граф кода: символы, вызовы, trace; Python, TS/JS, Java, Kotlin;
- память решений с provenance и устареванием;
- задачи с планом, шагами и acceptance;
- context pack — детерминированное рабочее множество;
- hybrid-компакция: must-have + хвост диалога, с fallback на модель;
- MCP-сервер и плагин OpenCode.

**Цифры.** На 10 задачах context pack дал cache_read −65,7% и prompt −64,1%
при acceptance 20/20. Hybrid на реальном проекте: total −40,5%, cache −39,8%,
acceptance 10/10. Это наши задачи и один проект, не гарантия для всех.

**Установка.**

```sh
pipx install "aiplat-core[mcp]"
aiplat --root /path/to/project index
aiplat --root /path/to/project brief
```

OpenCode: `./integrations/opencode/install.sh` из исходников.

**Что нужно.** Не звёзды, а реальные сценарии: где контекст рвётся, что
приходится повторять, какие языки и клиенты важны. Пишите в Discussions или
Issues; код и названия проектов не нужны.

## GitHub Discussion (announcement)

Заголовок: `aiplat 1.0.1: context pack, memory and code graph for long agent sessions`

Тело:

> aiplat is a local-first context layer for coding agents. It keeps a code
> graph, durable decisions, task plans, and a deterministic context pack
> outside the chat, so the agent reads code from disk by `file:line` instead
> of re-reading history.
>
> Install: `pipx install "aiplat-core[mcp]"`.
> Demo: `docs/assets/demo.gif`.
> Cases: `docs/cases/`.
>
> I am looking for real usage reports: where context breaks, which clients
> and languages matter, and what is still rough. Bug reports and anonymized
> before/after cases are the most useful.
