# Quick start for humans

[Русский](../09-quickstart.md) | English

Date: 2026-12-07.

## Requirements

- Python 3.11+;
- OpenCode (for the MCP mode);
- optional: JDK 17+ for Java projects, Node 20+ for TypeScript/JavaScript.

## 1. Install

From PyPI (distribution `aiplat-core`, CLI `aiplat`):

```sh
pipx install "aiplat-core[mcp]"
aiplat opencode install --projects-dir ~/projects
```

From source:

```sh
git clone https://github.com/skarncore/aiplat.git
cd aiplat
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp]"

# optional: TypeScript/JavaScript adapter
(cd ts && npm install)
```

The PyPI package ships the CLI, MCP server, and OpenCode integration assets.
`aiplat opencode install` installs the config (merged with the existing one),
rules, agents, commands, and plugin into `~/.config/opencode`. From source the
same is done by `integrations/opencode/install.sh`.

Verify:

```sh
.venv/bin/aiplat --help
.venv/bin/python -m pytest -q
```

## 2. Index a project

```sh
.venv/bin/aiplat --root /path/to/project index
.venv/bin/aiplat --root /path/to/project status
.venv/bin/aiplat --root /path/to/project brief
```

The language is detected automatically: `python`, `typescript`, `java`,
`kotlin`, `cpp`, or `polyglot`. To force it:

```sh
.venv/bin/aiplat --root /path/to/project index --language python
```

## 3. Connect to OpenCode (MCP)

In `~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "mcp": {
    "servers": {
      "aiplat": {
        "type": "local",
        "command": [
          "/ABS/PATH/aiplat/.venv/bin/python",
          "-m",
          "aiplat.mcp_server"
        ],
        "cwd": ".",
        "environment": {
          "PYTHONPATH": "/ABS/PATH/aiplat/src",
          "AIPLAT_AUTO_INDEX": "1",
          "AIPLAT_AUTO_REINDEX": "1"
        },
        "timeout": { "execution": 600000 }
      }
    }
  }
}
```

Replace `/ABS/PATH/aiplat` with the real path. Then:

```sh
opencode mcp list     # aiplat should be connected
```

## 4. Context and compaction plugin (optional)

The `aiplat-context` plugin provides:

- a project card and a context pack in the session instructions;
- a journal of read/edited files;
- checkpoint and hybrid handoff on compaction;
- JSONL analytics for compactions.

Install from PyPI/pipx:

```sh
aiplat opencode install --projects-dir ~/projects
opencode plugin list   # aiplat.context
```

Or from the repository:

```sh
cd /path/to/aiplat
./integrations/opencode/install.sh
```

Both use the same mechanism: the config gets the real aiplat path, an existing
`opencode.jsonc` is merged (with a `*.bak.*` backup), and other files are
installed with backups. Use `--config-dir` if needed (from source, set
`AIPLAT_ROOT` and `PROJECTS_DIR`). See
[`integrations/opencode/README.en.md`](../../integrations/opencode/README.en.md).

Plugin options in `opencode.jsonc`:

```jsonc
"plugins": [
  {
    "package": "./plugins/aiplat-context",
    "options": {
      "python": "<AIPLAT_ROOT>/.venv/bin/python",
      "pythonpath": "<AIPLAT_ROOT>/src",
      "compaction_mode": "hybrid"
    }
  }
]
```

`compaction_mode`: `model` | `deterministic` | `hybrid`.
`hybrid` is recommended, with a fallback to the model when the pack is weak.

## 5. After upgrading aiplat

New MCP server code is picked up by a **new process**. If the service is
already running:

```sh
opencode service restart
opencode mcp list
opencode plugin list
```

Sessions and history are preserved. If a tool is still missing, start a new
session: the MCP tool list is captured at connection time.

The plugin (`compaction_mode`, journal, JSONL) reloads when the config is saved;
a `location/reload` or saving `opencode.jsonc` is enough.

## 6. First prompts

```text
Where is <symbol> implemented and who calls it?
Remember this decision: ...
Create a task for ... with acceptance ...
Build a context pack for the current task.
```

## 7. Verify

```sh
opencode mcp list          # aiplat connected
opencode plugin list       # aiplat.context
.venv/bin/aiplat --root /path/to/project brief
```
