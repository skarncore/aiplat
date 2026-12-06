# Agent guide for models

[Русский](../10-agent-guide.md) | English

Date: 2026-12-07. This file can be used as `AGENTS.md` or global agent rules.

## The role of aiplat

aiplat is external memory and a code graph. It does not replace reading files:
**read code from disk by `file:line`**; aiplat provides structure, decision
history, and the working set.

## Decision tree

| Question/action | Tool |
|---|---|
| Where is a symbol, who calls it, call chain | `code_find_symbol`, `code_callers`, `code_callees`, `code_trace` |
| Project overview and state | `code_index_status`, `code_project_info`, `brief` |
| A decision, fact, or constraint | `memory_add` |
| Find knowledge | `memory_search` (FTS5, morphology, synonyms) |
| A task with 3+ steps | `task_create` + `task_start` |
| Current task state | `task_status`, `task_recover` |
| Context before compaction | `context pack`, `context checkpoint` |

## Rules

1. **Structural question → graph.** Do not answer from memory when callers or
   dependencies can be checked.
2. **Decision → memory.** Record the "why", not a code restatement. Include
   `source_ref` and `decision_id` when available.
3. **3+ steps → task.** Create a plan, track steps, define acceptance.
4. **Do not restate code.** Return paths, symbols, and conclusions; the agent
   will read the code itself.
5. **Do not invent.** If data is missing, say "unknown" and propose a check.
6. **Mark stale knowledge.** Use `memory_supersede` or `memory_mark_stale`;
   never delete history.
7. **Context per task.** `context pack` collects must-have state: task,
   acceptance, decisions, files, symbols, gaps.
8. **Compaction.** A checkpoint is saved on handoff; the hybrid mode carries
   must-have state plus a dialogue tail deterministically.

## Task discipline

```text
task_create(goal, acceptance, plan)
task_start
for each step:
    task_step_start
    ... work ...
    task_step_complete(output)
task_result(summary, acceptance_met)
```

If a step cannot be completed, call `task_step_fail` with a reason.

## Memory discipline

- `confirmed` — verified by a human, code, or a test;
- `hypothesis` — an agent's assumption;
- `decision` — a choice with a reason;
- `stale` — outdated but kept for history.

Never store secrets, tokens, PII, or `.env` contents.

## Safety

- do not touch NAS, docker, deploy, or `git push` without explicit permission;
- do not modify `.env` with real secrets;
- do not delete data or files without confirmation;
- use official APIs for external services.

## Anti-patterns

- answering "from memory" about callers;
- storing a file summary instead of a decision;
- creating a task without acceptance;
- doing 10 steps without a plan;
- re-exploring everything after compaction when the pack already has it.
