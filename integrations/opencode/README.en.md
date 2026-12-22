# OpenCode integration

Ready-made OpenCode configuration for aiplat: global settings, permissions,
agents, rules and the `aiplat-context` plugin.

[Русский](README.md) | English

## Contents

- `opencode.jsonc.template` — global config; `install.sh` substitutes the real
  aiplat path and projects directory.
- `aiplat-rules.md` — mandatory rules: graph, memory, tasks.
- `agents/aiplat.md` — agent for the `aiplat` MCP server.
- `agents/reviewer.md` — read-only subagent.
- `commands/review.md` — `/review` command.
- `install.sh` — installation with backups of existing files.
- `validate-jsonc.py` — dependency-free JSONC syntax check.
- Plugin: `plugins/opencode/aiplat-context/` at the repository root.

## Install

Install the core first (see `docs/en/09-quickstart.md`), then:

From PyPI/pipx (without cloning the repository):

```sh
pipx install "aiplat-core[mcp]"
aiplat opencode install --projects-dir ~/projects
opencode service restart   # if the service is already running
```

From source:

```sh
git clone https://github.com/skarncore/aiplat.git ~/aiplat
cd ~/aiplat
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp]"

./integrations/opencode/install.sh
opencode service restart   # if the service is already running
```

Both paths use one installer: `install.sh` calls `aiplat opencode install`.
The PyPI package already contains the integration assets.

By default the script takes `AIPLAT_ROOT` from the repository root and uses
`~/projects` as the projects directory. Override it if needed:

```sh
AIPLAT_ROOT=$HOME/aiplat \
AIPLAT_PYTHON=$HOME/aiplat/.venv/bin/python \
PROJECTS_DIR=$HOME/projects \
./integrations/opencode/install.sh
```

The script checks `src/aiplat` and the venv python, renders the config,
validates JSONC and installs:

| Source | Destination |
|---|---|
| `opencode.jsonc.template` | `~/.config/opencode/opencode.jsonc` |
| `agents/*.md` | `~/.config/opencode/agents/` |
| `commands/*.md` | `~/.config/opencode/commands/` |
| `aiplat-rules.md` | `~/.config/opencode/aiplat-rules.md` |
| `plugins/opencode/aiplat-context/` | `~/.config/opencode/plugins/aiplat-context/` |

Existing files are saved as `*.bak.<date>` before replacement. An existing
`opencode.jsonc` is **merged**: your model, `compaction`, other MCP servers,
plugins, instructions, and permissions are preserved; aiplat adds/updates its
own keys (`instructions`, `plugins`, `mcp.servers` `aiplat` and
`aiplat-graph`). Comments from the old JSONC are not preserved on merge — they
remain in the backup. Custom directories are supported:
`aiplat opencode install --config-dir ~/.config/opencode --projects-dir ~/my-projects`.

The `instructions` path must use `~/` or be absolute: a relative path is
resolved from the project directory, not from `~/.config/opencode`, and is
silently skipped.

## Permission logic

`permissions` rules are read top to bottom; **the last match wins**:

| Scope | Effect |
| --- | --- |
| Read, search and edit files | `allow` — no prompts |
| Access outside the project | `ask` — confirmation |
| `$PROJECTS_DIR/*` (default `~/projects/*`) | `allow` — no prompts |
| `~/.config/opencode/*` | read `allow`, edit `ask` |
| Any shell command | `ask` — confirmation |
| `ls`, `pwd`, `rg`, `grep`, `find`, `head`, `tail`, `jq`, `git status/diff/log/show`, etc. | `allow` — no prompts |
| `git commit`, `merge`, `push`, `reset`, `clean`, `checkout` | `ask` — confirmation |

`policies` are hard denials that cannot be bypassed with "Always allow" and
cannot be weakened by a project config:

- `sudo`, `doas`, `su`, `shutdown`, `reboot`, `diskutil`;
- `git push --force` / `git push -f`;
- reading `~/.ssh/*`, `~/.aws/credentials`, `~/.config/gh/hosts.yml`.

### Extending the allowlist

Add a rule **after** the generic
`{ "action": "shell", "resource": "*", "effect": "ask" }`.
A pattern ending with `" *"` also covers the call without arguments:

```jsonc
{ "action": "shell", "resource": "bun test *", "effect": "allow" },
{ "action": "shell", "resource": "npm run build *", "effect": "allow" },
```

Be careful with commands that can change files or access the network (`cat`,
`sed -i`, `curl`, `npm install`): keep them as `ask`.

## Agents and the `/review` command

- `agents/reviewer.md` — read-only subagent: `edit` is denied, so `write`,
  `edit` and `patch` cannot be called. Shell inherits global permissions
  (ask + read-only allowlist).
- `commands/review.md` — `/review [scope]` runs a review in a child session
  via `reviewer`. Without arguments it reviews uncommitted changes and the
  last commit.
- `agents/aiplat.md` — agent for the code graph, memory and tasks through the
  `aiplat` MCP server. Mode `all`: use it as the primary agent or call it as a
  subagent.

## `aiplat` MCP server

The global config connects the local `aiplat` stdio MCP server from
`AIPLAT_ROOT`:

```jsonc
"mcp": {
  "servers": {
    "aiplat": {
      "type": "local",
      "command": ["<AIPLAT_ROOT>/.venv/bin/python", "-m", "aiplat.mcp_server"],
      "cwd": ".",
      "environment": {
        "PYTHONPATH": "<AIPLAT_ROOT>/src",
        "AIPLAT_AUTO_INDEX": "1",
        "AIPLAT_AUTO_REINDEX": "1"
      }
    }
  }
}
```

- `cwd: "."` pins the server to the directory where OpenCode runs.
  `AIPLAT_AUTO_INDEX=1`: on first access the server creates
  `.aiplat/state.db` and indexes the directory.
- After editing the config run `opencode reload`; otherwise
  `opencode mcp list` may show `No MCP servers configured` even though
  `opencode debug config` already sees the server.
- Check: `opencode mcp list` → `✓ aiplat connected`.
- End-to-end check: `docs/analysis/2026-10-23-opencode-mcp-e2e.md`.

The template also connects a second `aiplat-graph` server with
`codemode: false` and `AIPLAT_TOOLS=graph`: 10 graph tools are visible to the
model directly, while memory and tasks stay in the main `aiplat` server (via
Code Mode). In a documentation-only project the `graph` profile exposes an
empty tool set so it does not consume context.

## `aiplat-context` plugin

`plugins/opencode/aiplat-context/index.js` does four things:

1. On the first prompt of a session it calls `aiplat brief` and puts a compact
   project card into the instructions: language, coverage, `stale`, active
   tasks, recent decisions. The card is refreshed after aiplat calls and
   edits.
2. After `write`/`edit`/`patch` of `.py`, `.java`, `.ts`, `.tsx`, etc. it
   schedules an incremental reindex with a 3-second delay. Plugin errors never
   crash the session: they go to the server log.
3. It writes the session journal: `read` (first time per file),
   `edit`/`write`/`patch` → `aiplat context note`. File contents are not
   stored — only paths.
4. On the `compaction` hook it builds a `context pack`, writes a checkpoint
   and injects the handoff into the instructions after compaction. The pack
   contains the task, acceptance, decisions, files/symbols and gaps; code is
   read from disk by `file:line`.

Compaction modes — `plugins[].options.compaction_mode`:

- `hybrid` (default) — replaces the summary only if the pack passes the
  positive `packUsable` gate; otherwise the model summary is kept and a
  regular project card is written to `instructions.entry`;
- `deterministic` — always use the deterministic handoff;
- `model` — legacy behavior, replace only when `quality.degraded`.

Useful plugin options:

- `options.root` — pins the project directory when the OpenCode session is
  open elsewhere; a relative path is resolved from the session directory. The
  path must exist and be a directory, otherwise the plugin logs an error and
  stays disabled — better than silently creating a second
  `.aiplat/state.db`. `root` must match the MCP server `cwd` and
  `AIPLAT_ROOT`.
- `options.python`, `options.pythonpath` — interpreter and PYTHONPATH.
- `options.reindex_timeout` — `aiplat index` timeout (120 s by default).

If an edit arrives while a reindex is already running, the plugin does not drop
it: exactly one follow-up pass runs after the current one finishes.

Compaction metrics go to `.aiplat/compaction_events.jsonl` (no summary text
or secrets). Analysis: `scripts/analyze_compaction_events.py`.

## Layout

```
aiplat/
├── src/aiplat/                  # core
├── plugins/opencode/
│   └── aiplat-context/          # OpenCode plugin
├── integrations/opencode/
│   ├── opencode.jsonc.template
│   ├── aiplat-rules.md
│   ├── agents/
│   ├── commands/
│   ├── install.sh
│   └── validate-jsonc.py
└── docs/
```

## Pitfalls

- Global permissions apply to **all** projects. Keep narrow permissions in a
  project config.
- `shell` runs with your user's rights: the allowlist is convenience, not a
  sandbox.
- "Always allow" is stored per project and cannot override a `deny` from
  `policies`.

## License

Apache-2.0 — see [LICENSE](../../LICENSE).
