# Case 01: long sessions and cache read

[Русский](../01-long-sessions.md) | English

## Problem

A long session spends most of its budget re-reading context, not doing work.
Across our sessions over 30 days:

| Metric | Value |
|---|---:|
| Total tokens | 10.82B |
| Cache read share | 98.56% |
| Median prompt | 382k tokens |
| p90 prompt | 736k |
| Maximum | 853k |
| Share of the two largest sessions | 85.4% |

In other words, 98 out of 100 tokens are already-read context. Fresh input,
output, and reasoning together are under 2%.

## What we changed

1. **Context pack** — a deterministic working set: task, decisions, files,
   symbols, gaps. Code is not paraphrased; it is read from disk by
   `file:line`.
2. **Hybrid handoff** — on compaction, must-have state plus the dialogue tail
   instead of an expensive summary of the whole history.
3. **Positive gate**: if the pack is weak, the model summary is kept. Quality
   wins over savings.

## A/B result

10 tasks, two arms: `full context` and `context pack`. One model, identical
prompts, local tests.

| Metric | Full | Pack | Δ |
|---|---:|---:|---:|
| cache read | 1,462,784 | 501,760 | **−65.7%** |
| prompt total | 1,640,752 | 588,210 | −64.1% |
| total | 1,668,021 | 605,109 | −63.7% |
| acceptance | 10/10 | 10/10 | 0 |
| time | 347.4 s | 229.8 s | −33.9% |

A separate check on a real compaction: prompt dropped from **805,964** to
**13,180** tokens (−98.4%), cache read from 802,944 to 640.

## What did not work / limitations

- Savings depend on session shape. Short tasks benefit less.
- If a project has no tasks, decisions, or index, the pack is weak and the
  gate falls back to the model. That is expected: an empty pack must not
  replace the summary.
- 10 tasks is a small sample; acceptance covers only our scenarios.
- Cost was not recorded in the source data (`cost = 0`), so we count tokens,
  not money.

## Takeaway

The main overspend is not output but repeated context reads. Context pack and
hybrid handoff cut it by tens of percent without hurting acceptance on our
tasks.
