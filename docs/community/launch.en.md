# Launch copy for first users

[Русский](launch.md) | English

Drafts for announcements. Adapt to the platform and check its self-promotion
rules before posting.

## Short (Telegram / X / Mastodon)

> I built aiplat — a local context layer for AI coding agents: code graph,
> durable decisions, tasks, and a deterministic context pack. In our long
> sessions 98.56% of tokens went to cache reads; context pack cut that by
> ~66% on our tasks without hurting acceptance.
>
> Install: `pipx install "aiplat-core[mcp]"`.
> Works with OpenCode and any MCP client; the plugin is installed from source.
> Demo: https://github.com/skarncore/aiplat#demo
> Cases: https://github.com/skarncore/aiplat/tree/main/docs/cases
>
> Real cases and bugs are welcome: https://github.com/skarncore/aiplat/discussions

## Long (Reddit / OpenCode / blog)

**Problem.** In long sessions the agent spends almost everything re-reading
context. Over our 30 days: 10.82B tokens, 98.56% cache read, median prompt
382k. Compaction re-summarizes everything and is expensive too.

**What I built.** aiplat keeps working state outside the chat:

- code graph: symbols, calls, traces; Python, TS/JS, Java, Kotlin;
- durable decisions with provenance and staleness;
- tasks with plans, steps, and acceptance;
- context pack — a deterministic working set;
- hybrid compaction: must-have state + a dialogue tail, with a model fallback;
- MCP server and an OpenCode plugin.

**Numbers.** On 10 tasks, context pack gave cache_read −65.7% and prompt
−64.1% with acceptance 20/20. Hybrid on a real project: total −40.5%, cache
−39.8%, acceptance 10/10. These are our tasks and one project, not a
universal guarantee.

**Install.**

```sh
pipx install "aiplat-core[mcp]"
aiplat --root /path/to/project index
aiplat --root /path/to/project brief
```

OpenCode: run `./integrations/opencode/install.sh` from the source repository.

**What I need.** Not stars, but real scenarios: where context breaks, what
you have to repeat, which languages and clients matter. Post in Discussions
or Issues; no code or project names needed.

## GitHub Discussion (announcement)

Title: `aiplat 1.0.1: context pack, memory and code graph for long agent sessions`

Body:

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
