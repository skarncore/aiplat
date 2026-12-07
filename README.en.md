# ai-platform

[Русский](README.md) | English

A local-first development platform for AI agents: multi-step task orchestration,
long-term memory, language-agnostic code intelligence, and context handoff.

The core is model- and language-agnostic. Current adapters: **Python**,
**TypeScript/JavaScript**, **Java**, and **polyglot** projects. New languages plug
in through adapters with the same JSON contract.

## Why

Long AI coding sessions drift:

- the useful context gets buried in hundreds of messages;
- compaction re-summarizes everything and gets expensive;
- decisions are forgotten or contradicted;
- structural questions are answered from memory instead of the code.

`aiplat` keeps the working state **outside the chat**: a code graph, durable
decisions, task plans, and a deterministic context pack. The agent reads code
from disk by `file:line`; `aiplat` provides structure and history.

## What you get

- **Code graph** — symbols, callers, callees, traces, dependencies.
- **Durable memory** — decisions with provenance, confidence, and staleness.
- **Tasks** — goals, plans, steps, acceptance, append-only results.
- **Context pack** — a bounded, deterministic working set for handoff.
- **Hybrid compaction** — must-have state + a short dialogue tail instead of a
  costly model summary, with a safe fallback to the model.
- **Memory search** — FTS5 trigram, Russian morphology, `ё→е`, synonyms.
- **MCP server** for OpenCode and an optional context/compaction plugin.

## Demo

![aiplat demo](docs/assets/demo.gif)

The scenario and demo project live in [`examples/demo`](examples/demo). Terminal
recording: [`docs/assets/demo.cast`](docs/assets/demo.cast).

## Benchmarks (our tasks and sessions)

| Metric | Result |
|---|---|
| Context pack A/B, 10 tasks | acceptance 20/20, cache_read −65.7%, prompt_total −64.1% |
| Hybrid A/B, 5 tasks × 2 repeats | acceptance 10/10, total −40.5%, cache_read −39.8%, time −49.3% |
| Memory search | recall 1.0 vs 0.0 for the old LIKE search |
| 30-day usage audit | 98.56% of prompt tokens were cache reads; output+reasoning 0.19% |

These are internal measurements on our own repositories and sessions, not a
universal guarantee. Details are in `docs/analysis/`.

## Supported languages

| Language | Status |
|---|---|
| Python | supported |
| TypeScript / JavaScript | supported |
| Java | supported |
| Polyglot (Python + TS + Java) | supported |
| Kotlin | supported (`.kt`, `.kts`, heuristic parser) |
| Go, Rust, C#, C/C++, Swift, PHP, Ruby | not supported |

Code in an unsupported language is not indexed; memory, tasks, and context
packs still work.

## Quick start

From PyPI (distribution `aiplat-core`, CLI `aiplat`):

```sh
pipx install "aiplat-core[mcp]"
```

From source:

```sh
git clone https://github.com/skarncore/aiplat.git
cd aiplat
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp,dev]"

# optional: TypeScript/JavaScript adapter
(cd ts && npm install)

.venv/bin/aiplat --root /path/to/project index
.venv/bin/aiplat --root /path/to/project brief
```

OpenCode integration (MCP, rules, agents, plugin):
[`integrations/opencode/README.en.md`](integrations/opencode/README.en.md).
The PyPI package ships the CLI and MCP server; the OpenCode plugin and
integration are not part of the wheel and are installed from source via
`integrations/opencode/install.sh`.

Case studies: [`docs/cases/en/README.md`](docs/cases/en/README.md).
Feedback: [`docs/en/12-feedback.md`](docs/en/12-feedback.md).

### OpenCode MCP setup

Add to `~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "mcp": {
    "servers": {
      "aiplat": {
        "type": "local",
        "command": [
          "/ABS/PATH/ai-platform/.venv/bin/python",
          "-m",
          "aiplat.mcp_server"
        ],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/ABS/PATH/ai-platform/src",
          "AIPLAT_AUTO_INDEX": "1",
          "AIPLAT_AUTO_REINDEX": "1"
        },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

Then:

```sh
opencode mcp list     # aiplat should be connected
```

After upgrading `aiplat`, restart the service so the MCP process reloads the
new code:

```sh
opencode service restart
opencode mcp list
```

## Documentation

- [Quick start for humans](docs/en/09-quickstart.md)
- [Agent guide for models](docs/en/10-agent-guide.md)
- [Publishing and monetization](docs/en/11-publishing.md)
- [Architecture](docs/02-architecture.md)
- [Context pack](docs/07-context-pack.md)
- [Memory search](docs/08-memory-search.md)

## Limitations

- Local-first: no cloud sync or team sharing yet.
- Semantic search relies on a small synonym map, not embeddings.
- Kotlin is not supported yet.
- Benchmarks are from our own workloads; your results will vary.

## Contributing

Issues and pull requests are welcome. Before a public release, add a license
(Apache-2.0 is recommended), CI, and a security policy.

## License

To be added before the public release. Apache-2.0 is the recommended choice
(patent grant, permissive use).
