# Case studies

Three short write-ups: what aiplat changes, why it matters, and where the
limits are. All projects are anonymized; there is no code or task
description, only aggregates.

[Русский](../README.md) | English

| Case | Summary |
|---|---|
| [01. Long sessions](01-long-sessions.md) | Why cache read dominates and what a context pack changes |
| [02. Real project](02-real-project.md) | 5 tasks × 2 runs: hybrid vs model summary |
| [03. Kotlin](03-kotlin.md) | A new language without a compiler or tree-sitter |

## General limitations

- These are our tasks, sessions, and one project per case. This is not a
  guarantee of "−40% for everyone".
- We measure tokens, not money: the source data has `cost = 0`.
- Acceptance means local tests plus a hidden check written after the agent
  run. It guards against overfitting to tests, not a universal quality metric.
- Project names, session ids, file names, and test names are not published.
