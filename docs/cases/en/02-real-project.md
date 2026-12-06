# Case 02: hybrid compaction on a real project

[Русский](../02-real-project.md) | English

## Context

An anonymized monorepo: Java + Python + TypeScript, 222 files, 3,680 symbols
in the graph. It is a live project with local tests, several services, a
frontend, and integrations.

We tested ordinary engineering tasks in isolated worktrees, not a synthetic
benchmark.

## Method

- 5 tasks, 4 runs per task: 2 for `model` and 2 for `hybrid` (20 in total).
- One model, one agent, the same starting context.
- Isolation: a separate worktree per run, a copy of state, no network,
  secrets, or infrastructure access.
- Acceptance: existing tests plus a hidden check written **after** the run.
  The agent never sees it.
- We record `input`, `cache_read`, `output`, `reasoning`, `total`, and time.

## Result

| Task | acceptance | total model | total hybrid | Δ |
|---|---|---:|---:|---:|
| task-1 | 2/2 | 1,266,622 | 860,813 | −32.0% |
| task-2 | 2/2 | 827,718 | 480,136 | −42.0% |
| task-3 | 2/2 | 997,696 | 515,884 | −48.3% |
| task-4 | 2/2 | 907,122 | 349,577 | −61.5% |
| task-5 | 2/2 | 788,850 | 640,241 | −18.8% |

| Metric | model | hybrid | Δ |
|---|---:|---:|---:|
| acceptance | 10/10 | 10/10 | 0 |
| total (sum) | 9,576,016 | 5,693,302 | **−40.5%** |
| cache read (sum) | 8,651,008 | 5,209,472 | −39.8% |
| fresh input | 804,704 | 438,842 | −45.5% |
| time | 1,259 s | 639 s | −49.3% |

hybrid is cheaper by `total` in **5 out of 5** tasks. Quality did not drop:
acceptance is identical.

## The honest downside

In a separate experiment on a long live session, compaction produced
`cache read` −62…64% and `total` −50…61%, but **time grew 2.6–5×**: building
the handoff costs generation. Token savings are not free.

That is why hybrid is enabled by default but gated: weak state falls back to
the model summary instead of an empty pack.

## Limitations

- One project, 5 tasks, one model. The numbers do not automatically transfer
  to other codebases.
- We wrote the tasks; they do not cover the full range of development work.
- A hidden check guards against overfitting but does not measure "human"
  code quality.
- Time includes agent work and compaction; absolute values vary by machine.

## Takeaway

On a real project, hybrid preserved acceptance and cut total token volume by
about 43%. The main trade-off is compaction time, so the behavior must stay
controllable.
