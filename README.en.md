# ai-platform

[Русский](README.md) | English

A local-first development platform for AI agents: multi-step task orchestration,
long-term memory, language-agnostic code intelligence, and context handoff.

The core is model- and language-agnostic. Current adapters: **Python**,
**TypeScript/JavaScript**, **Java**, **Kotlin**, **C/C++**, and **polyglot**
projects. New languages plug in through adapters with the same JSON contract.

## Why

Long AI coding sessions drift:

- the useful context gets buried in hundreds of messages;
- compaction re-summarizes everything and gets expensive;
- decisions are forgotten or contradicted;
- structural questions are answered from memory instead of the code.

`aiplat` keeps the working state **outside the chat**: a code graph, durable
decisions, task plans, and a deterministic context pack. The agent reads code
from disk by `file:line`; `aiplat` provides structure and history.

## In short

- **Understands code structure**: finds functions, classes, and methods, and
  shows calls, dependencies, API routes, and React component relations;
  supports Python, JavaScript/TypeScript, Java, Kotlin, and C/C++.
- **Helps the agent avoid guessing**: gives exact code references and shows
  where a relation is proven and where it is not.
- **Remembers decisions**: keeps agreements, reasons, and conditions,
  distinguishes confirmed facts, hypotheses, and stale notes, supports semantic
  search and superseding old records.
- **Tracks tasks**: plan, steps, progress, result, and acceptance; recovery
  after a failure.
- **Assembles context deterministically**: a package for handoff or history
  compaction is built by rules from must-have state, decisions, important files,
  and open questions rather than re-summarized by a model; the same input
  yields the same result.
- **Saves tokens**: hybrid compaction keeps the must-have core and a short fresh
  dialogue tail instead of an expensive summary of the whole history; answers
  are compact by default and full on request.
- **Fits into the workflow**: an AI-assistant tool, a CLI, and an OpenCode
  plugin; everything is stored locally with no mandatory external services.
- **Useful even without code**: in documentation projects, memory, tasks, and
  context keep working.

## What you get

**Code graph**

- **Five languages and polyglot**: Python, TypeScript/JavaScript, Java,
  Kotlin, C/C++ in one graph; automatic language detection; adapters share one
  JSON contract.
- **Code graph without re-telling**: symbols, calls, dependencies, `trace`,
  name/token search, `code_symbol_context` — symbol, relations, and related
  knowledge.
- **Honest relations**: `resolution=exact|external|unresolved`,
  `dispatch=direct|interface|virtual`, `internal_resolution_rate`,
  `unresolved_references`, `coverage`, and `diagnostics`; external calls are
  not indexing defects.
- **React relations** — `renders` (component → component) and `hook`
  (component → project `use*`) in the graph.
- **FastAPI/Flask** — `route` from a handler to its declared path.
- **Call scopes** — `scope=prod|test|docs` on `callers`/`callees`; counters
  for every scope and unresolved references stay in the response.
- **Java without a build tool or network**: JDK Compiler API, offline
  Maven/Gradle jar resolution (including Android/AAR); an explicit
  `--classpath` is remembered between runs.
- **Safe reindexing and fast change detection**: the `mtime` fast path skips
  hashing files whose size and modification time did not change; incremental
  updates for all adapters; file lock including Windows; auto-index via
  `AIPLAT_AUTO_INDEX`/`AIPLAT_AUTO_REINDEX`.

**Memory and tasks**

- **Durable memory** of decisions with provenance: `status`, `confidence`,
  `source_ref`, `valid_from`/`valid_to`, `meta`, `decision_id`.
- **Knowledge lifecycle**: `hypothesis`/`confirmed`/`stale`,
  `memory_supersede`, `memory_mark_stale`, duplicate protection by
  `decision_id`.
- **Memory search**: FTS5 trigram, Russian morphology, `ё→е`, synonyms;
  `memory_search` by query and `symbol_id`, `memory_list` with `kind`,
  `status`, `decision_id`, `source_ref` filters; `stale` is hidden by default.
- **Knowledge–graph link**: `symbol_id` on add/search, knowledge in
  `code_symbol_context`; the link is advisory — reindexing may change ids.
- **Tasks**: goals, plans, steps, dependencies, attempts, checkpoints, events,
  `acceptance`, recovery after a crash (`task_recover`), and cancel.
- **Task results**: append-only revisions with `acceptance_met`/`acceptance_note`,
  `task_list`, `task_get`, `task_result`.

**Context and savings**

- **Context pack** — a bounded, deterministic working set for handoff: budget,
  must-have, `packUsable` quality gate.
- **Session journal** — notes, checkpoints, and handoff
  (`aiplat context note|checkpoint|pack`).
- **Hybrid compaction** — must-have state + a short dialogue tail instead of a
  costly model summary, with a safe fallback to the model and a metrics journal
  `.aiplat/compaction_events.jsonl`.
- **Token savings**: fewer cache reads and prompt tokens at the same acceptance.
- **Fewer service tokens**: a compact index status by default; the full
  response is available with `full=true`.

**Integration**

- **MCP server**: 25 tools, stdio, one project; `AIPLAT_TOOLS=auto|base|memory|all|graph|none`
  profiles with profile-specific instructions; the graph can be attached as a
  second `aiplat-graph` server.
- **CLI**: `index`, `status`, `brief`, `find`, `callers`, `callees`, `trace`,
  `deps`, `memory`, `task`, `context`, `demo`.
- **OpenCode plugin `aiplat-context`**: project card, session journal, hybrid
  compaction, auto-reindex on file changes; installed separately from source.
- **OpenCode integration**: MCP config, global rules, agents, commands.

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
| Kotlin (`.kt`, `.kts`) | supported, heuristic parser |
| C/C++ (`.c`, `.h`, `.cc`, `.cpp`, `.cxx`, `.hpp`, `.hh`, `.hxx`) | supported, heuristic parser |
| Polyglot (Python + TS + Java + Kotlin + C/C++) | supported |
| Go, Rust, C#, Swift, PHP, Ruby | not supported |

Code in an unsupported language is not indexed; memory, tasks, and context
packs still work.

## Status

| Subsystem | State |
| --- | --- |
| Task state (SQLite, checkpoints, events) | ready |
| Execution engine (dependencies, retries, recovery) | ready |
| Java adapter (JDK Compiler API, type attribution) | ready |
| Kotlin adapter (heuristic parser) | ready |
| C/C++ adapter (heuristic parser, no compiler required) | ready |
| Python adapter (stdlib `ast`, no code imports) | ready |
| TypeScript/JavaScript adapter (TS Compiler API, Node optional) | ready |
| Polyglot: Python + TypeScript + Java + Kotlin + C/C++ in one graph | ready |
| Code index, callers/callees/trace, change detection (`mtime` fast path), safe incremental reindex, Windows lock | ready |
| Durable memory (SQLite, provenance, freshness, symbol links) | ready |
| Memory management (get/list/supersede/stale, `meta` and `decision_id`) | ready |
| MCP interface for OpenCode (stdio, up to 25 tools, per-project profile, compact status) | ready |
| Step-by-step task execution by an agent (plan, attempts, checkpoints) | ready |
| Task result (append-only, acceptance, revision history) | ready |
| Graphiti + Neo4j | Neo4j 2026.10.0 and JDK 21 running; Graphiti 0.31.2 installed; waiting for an external LLM/embeddings profile |
| TAKT | 0.72.0 installed, outside the critical path; not used |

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
source .venv/bin/activate
pip install -e ".[dev,mcp]"

# optional: TypeScript/JavaScript adapter
(cd ts && npm install)

pytest -q                      # 298 tests
aiplat demo                    # demo task: plan → steps → checkpoints → events
```

OpenCode integration (MCP, rules, agents, plugin):
[`integrations/opencode/README.en.md`](integrations/opencode/README.en.md).
The PyPI package ships the CLI and MCP server; the OpenCode plugin and
integration are not part of the wheel and are installed from source via
`integrations/opencode/install.sh`.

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

## Graph accuracy

A relation is marked `resolution=exact` only when the adapter has proven the
target: Java through the compiler and classpath, Python statically through the
AST (local and imported names), TypeScript/JavaScript through the TypeScript
compiler (TS Compiler API via Node when the adapter is available). Otherwise
it is `unresolved` with the expression text; calls into imported external code
and builtins are marked `external` and
are not counted as defects. For methods, `dispatch` is also reported:

- `direct` — static/private/final;
- `interface` — the target is declared in an interface, and the runtime
  implementation is not statically provable;
- `virtual` — an overridable class method.

So `callers` of an interface implementation stays empty until a call is proven:
that is an honest precision boundary, not an indexing failure.

Kotlin and C/C++ are parsed heuristically: `exact` is used only for an
unambiguously resolved local target, and other calls stay `unresolved`.

An explicit `--classpath` is stored in the index state and reused by full
reindexing until `pom.xml`/`build.gradle` changes. If a jar disappears or the
set is cleared with an empty value, the classpath is collected again.

Python is dynamic, so only statically provable calls are resolved: functions and
classes in the current module, imported names, `self.method(...)`,
`ClassName().method(...)`, and `module.func(...)`. Calls through attributes of
unknown objects, `getattr`, factories, and `super()` remain `unresolved` with
the expression text. Methods are marked `dispatch=virtual`: a subclass may
override the call. Inheritance of resolvable base classes is written to
`code_relations` as `extends`, including bases imported from another module.

## Projects without code

If a project has no sources in supported languages (`.py`,
`.ts`/`.tsx`/`.js`/`.jsx`, `.java`, `.kt`/`.kts`, C/C++ files) and no build
markers (for example, docs only), `aiplat index` finishes successfully: the
language is reported as `java` (the
first adapter wins ties), with zero files and symbols and `stale=false`. This is
normal, not an error: Markdown is not indexed.

Practical consequences:

- `code_find_symbol`, `code_callers`, `code_trace`, and other graph tools return
  empty results;
- `code_index_status` shows `files=0`, `symbols=0`, `stale=false`;
- `code_reindex` is unnecessary and will not produce new data;
- memory and tasks work as usual: they do not depend on the graph.

For a docs project, the value comes from `memory_*`, `task_*`, and project rules
(`AGENTS.md`, decision journal, section index) — see `docs/05-practice.md`.

## Documentation

- [Quick start for humans](docs/en/09-quickstart.md)
- [Agent guide for models](docs/en/10-agent-guide.md)
- [Publishing and monetization](docs/en/11-publishing.md)
- [Architecture](docs/02-architecture.md)
- [Architecture overview](docs/04-architecture-overview.md)
- [Context pack](docs/07-context-pack.md)
- [Memory search](docs/08-memory-search.md)
- [Changelog](CHANGELOG.md)
- [Feedback](docs/en/12-feedback.md)
- Case studies: [`docs/cases/en/README.md`](docs/cases/en/README.md)

## Limitations

- **Java** needs a correct classpath and JDK 17+. Maven/Gradle modules are
  indexed in separate javac passes: internal dependencies come from
  `pom.xml`/`build.gradle`, and ready class directories are used as the
  classpath. External jars are resolved offline from local caches: Maven —
  `~/.m2/repository` (or `AIPLAT_MAVEN_REPO`, `settings.xml` `localRepository`),
  Gradle — `~/.gradle/caches/modules-2/files-2.1` (or `AIPLAT_GRADLE_CACHE`).
  Maven properties/dependencyManagement/classifier and Gradle coordinates,
  version variables, `gradle.lockfile`, `gradle/libs.versions.toml`, and the
  local module cache are supported. The build tool (`mvn`/`gradle`) is never
  run and the network is not used. An explicit `--classpath` takes precedence
  and disables auto-resolution; the set is remembered between runs, rebuilt
  when build files change or a jar disappears, and cleared by an empty value.
  If a jar is missing locally, the call remains
  `unresolved`, and diagnostics carry a warning with the coordinate.
  Diagnostics are stored in `index_meta` and exposed by `code_index_status` as
  `diagnostics` and `diagnostics_detail`.
  Gradle dependencies are expanded transitively through POMs in the local
  cache: `compile`/`runtime` only, skipping `test`/`provided`/`system` and
  `optional`, with cycle protection and `depth=8` / `nodes=400` limits; for
  Kotlin Multiplatform the `-jvm` variant is used. For Android, `android.jar`
  is added from the SDK (`ANDROID_HOME`, `ANDROID_SDK_ROOT`,
  `AIPLAT_ANDROID_SDK`, or standard paths), and AARs are expanded to
  `classes.jar` from Gradle transforms; nested module build files are included.
  Maven transitive dependencies, parent POMs, BOM imports, and profiles are
  not expanded yet: only dependencies and management within the POMs that are
  read are resolved. Versionless dependencies whose version comes from a
  parent/BOM are not resolved either. A jar appearing in the local cache
  without a build-file change does not make the index stale — after installing
  a dependency, run `aiplat index --full`. A `projectDir` overridden in
  `settings.gradle` is honored when resolving dependencies. With an incomplete
  classpath, some calls stay `unresolved`, including during partial indexing.
- Identical FQNs in independent modules are not merged: their ids get a
  `<module>:` prefix. Unique names keep the previous format. A multi-module
  project is fully reindexed after such a change.
- Source discovery is limited to 9 levels and skips `.git`, `.hg`, `.svn`,
  `.venv`, `venv`, `node_modules`, `build`, `target`, `out`, `dist`,
  `__pycache__`, `.tox`, and other service directories; for non-standard
  layouts, roots are set explicitly (`--source` per adapter or `source_roots` in MCP). Root sets are
  stored per adapter (`scopes`) rather than as one shared root: Python `src/`,
  TypeScript `source_roots`, and Java are checked independently, so a polyglot
  project does not widen another adapter's scope on reindex. TypeScript honors
  `source_roots` and no longer treats `tsconfig.json` as a source file.
- **Python**: `src/` layout is detected automatically (otherwise the root is
  indexed); `tests/` is excluded when `src/` exists. To include tests, set roots
  explicitly (`--source` in the CLI or `source_roots` in MCP); the selected set
  is kept across full reindexes. A syntactically broken file goes to
  `diagnostics`, and the remaining files are still indexed. Dynamic calls,
  re-exports, signature-changing decorators, and attributes of unknown objects
  are not resolved — they are `unresolved`, not guesses.
- Reindexing is safely incremental: with no changes the adapter does not run;
  when existing files change without structural changes, only changed files are
  updated (Python, Java, TypeScript, Kotlin, C/C++, and polyglot). For
  Java, the class hierarchy, modifiers, and symbol signatures must also be
  unchanged; other sources are passed to javac via `-sourcepath`. Adding or
  removing a file or symbol, changing the hierarchy, modifiers, or signatures,
  or a syntax error triggers a full reindex. A partial update runs in one
  transaction. Source suffixes are stored in index metadata, so a new `.py` is
  discovered in a Python project and a `.java` in a Java project. For Java,
  `code_files` includes `pom.xml`/`build.gradle`/`settings.gradle`, as well as
  `gradle.lockfile` and `gradle/libs.versions.toml`; editing them or adding a
  new build file at the root or in a module directory makes the index stale.
  A multi-module project is fully reindexed after such a change.
- MCP task tools work with an already initialized project (an `aiplat index`
  run, an existing DB, or `AIPLAT_AUTO_INDEX=1`). The server does not execute
  steps itself: the agent calls `task_step`; after an agent crash, a step stays
  `running`, and `task_recover` resumes it while accounting for attempts
  already spent.
- Memory is stored in SQLite; Graphiti/Neo4j are installed but not connected
  yet. Superseding and staling a knowledge version are available in MCP
  (`memory_supersede`, `memory_mark_stale`) and CLI (`aiplat memory supersede`,
  `aiplat memory stale`). The link between a knowledge item and a symbol is
  advisory: reindexing may change identifiers,
  so `code_symbol_context` honestly returns `symbol_found=false` while keeping
  the knowledge history. There is no hard FK to `code_symbols`.
- The MCP server is stdio-only and serves one project (the process working
  directory); there is no network listener or authentication.
- Steps run in threads of one process: a process crash does not cancel steps
  already started, and recovery relies on state in SQLite.
- Benchmarks are from our own workloads; your results will vary.

## License

Apache-2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
