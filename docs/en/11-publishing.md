# Publishing and monetization

[Русский](../11-publishing.md) | English

Date: 2026-12-12.

## 1. Before publishing

### Required

- [ ] **LICENSE.** Apache-2.0 (patent grant) or MIT.
- [ ] **README** with value, quick start, features, benchmarks, and limitations.
- [ ] **CONTRIBUTING.md**, **SECURITY.md**, **CHANGELOG.md**.
- [x] **CI**: pytest (3.11–3.13), `node --test` for the OpenCode plugin,
      `npm ci` for the TS indexer.
- [x] **Secrets**: `gitleaks 8.30.1` over 68 commits — 0 findings. `.env`,
      `.aiplat/state.db`, `*.db`, logs and tokens are not tracked.
- [x] **Personal paths**: replaced with `$HOME` in the working tree and
      history; rewritten with `git filter-repo`, no occurrences left.
- [ ] **Cleanliness check**: `git status`, `git ls-files | grep -i env`.

### Repository layout

One public monorepo `aiplat`:

- `src/aiplat/` — core: CLI, MCP, graph, memory, tasks;
- `plugins/opencode/aiplat-context/` — OpenCode plugin;
- `integrations/opencode/` — config template, rules, agents, install script;
- `docs/` — Russian/English documentation.

The PyPI distribution is named `aiplat-core`: `aiplat` has been taken by an
unrelated package since 2018. Import and CLI stay `aiplat`.

### Packaging

- [x] **PyPI name**: `aiplat` is taken, publish as `aiplat-core`;
- `pipx install "aiplat-core[mcp]"` and the `aiplat` CLI;
- `python -m aiplat.mcp_server` as the MCP entrypoint;
- [x] wheel + sdist built (`aiplat_core-1.2.0`) and attached to the release;
- [x] version `1.2.0`, tag `v1.2.0`, GitHub Release published;
- [x] install smoke test for wheel and sdist in a clean venv.

### PyPI: published

`aiplat-core 1.2.0` is published:
https://pypi.org/project/aiplat-core/ (Trusted Publishing, OIDC).
Verified: `pipx install "aiplat-core[mcp]"` → `aiplat 1.2.0`.
Release 1.2.0 is the token-efficiency and MCP/plugin reliability release:
compact `code_index_status` with `full=true`, the `mtime` fast path, persisted
classpath, Windows lock, profile-specific instructions, `options.root`
validation, and `windowsHide`.

The previous 1.1.0 release was the graph-accuracy release: per-adapter scopes,
TypeScript `source_roots`, Python `extends`, Android SDK/Gradle AAR, transitive
Gradle POMs, and diagnostics in `index_meta`.

`.github/workflows/publish.yml` publishes via OIDC without secrets.
For the next release:

1. Bump the version and CHANGELOG, create a tag.
2. Publish a GitHub Release — the workflow attaches artifacts and uploads to PyPI.
3. Verify the install in a clean environment.

The wheel includes the OpenCode integration assets: `aiplat opencode install`
installs the config, rules, agents, commands, and plugin from pipx/PyPI.
From source the same is done by `integrations/opencode/install.sh`.

### README structure

1. One sentence: what it is and who it is for.
2. Problem: long sessions lose context; tokens get expensive.
3. Features: code graph, memory, tasks, context pack, hybrid handoff.
4. Benchmarks (below).
5. Quick start (link to `docs/en/09-quickstart.md`).
6. Architecture and limitations.
7. License.

## 2. Benchmarks for the README

Our internal measurements (not a universal guarantee):

| Metric | Result |
|---|---|
| 30 days, all sessions | 10.82B tokens, 98.56% cache reads |
| Context pack A/B, 10 tasks | acceptance 20/20, cache_read −65.7%, prompt_total −64.1% |
| Hybrid A/B, 5 tasks × 2 | acceptance 10/10, total −40.5%, cache −39.8%, time −49.3% |
| Memory search | recall 1.0 vs 0.0 for the old LIKE search |
| Tests | 304 |

Wording: "on our tasks and sessions", with the limitations stated.

## 3. Monetization

### What can realistically be sold

A local CLI is hard to monetize on its own. The value is in team and enterprise
tooling:

| Model | What is sold |
|---|---|
| Open-core | free core; paid team/cloud features |
| SaaS | shared memory, dashboards, token analytics, SSO, audit, retention |
| Enterprise | on-prem, policies, support, SLA, integrations |
| Support/consulting | adoption, training, context and token audits |
| Sponsorship | GitHub Sponsors, grants, corporate sponsors |

### Candidate paid features

- shared memory and graph across a team and multiple repositories;
- token and cache analytics per session/task;
- policies: what may and may not be indexed;
- audit log and roles;
- hosted MCP / cloud index;
- Jira/Linear/GitHub integrations;
- private models and embeddings.

### Ideal customer profile

- teams already using AI agents on large repositories;
- pain with tokens/cache and context loss;
- multiple languages and monorepos;
- privacy requirements (local/on-prem).

### Honest assessment

- competitors: OpenCode, Claude Code, GitHub Copilot, Cursor, Sourcegraph;
- a local tool is easy to copy; the moat is data, integrations, and trust;
- first get users and case studies, then sell;
- do not promise "40% savings" as a guarantee; those are our measurements.

### Launch plan

1. Public repository + Apache-2.0 + a README with benchmarks.
2. A demo (asciinema/GIF) and 2–3 case studies.
3. PyPI + `pipx install`.
4. GitHub Actions + releases.
5. Get 10–20 users, metrics, and feedback.
6. Only then add paid team features.
