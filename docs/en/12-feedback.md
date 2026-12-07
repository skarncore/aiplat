# Feedback

[Русский](../12-feedback.md) | English

Three kinds of reports are useful: bugs, ideas, and real cases.

## Where to post

| What | Where |
|---|---|
| Question, idea, "show your setup" | [Discussions](https://github.com/skarncore/aiplat/discussions) |
| Reproducible bug | [Bug report](https://github.com/skarncore/aiplat/issues/new?template=bug.yml) |
| New feature or adapter | [Feature request](https://github.com/skarncore/aiplat/issues/new?template=feature.yml) |
| Before/after case | [Usage case](https://github.com/skarncore/aiplat/issues/new?template=case.yml) |
| Vulnerability | privately, via [SECURITY.md](../../SECURITY.md) |

## What to include

- `aiplat --version`;
- client: CLI, OpenCode, or another MCP client;
- OS and Python version;
- minimal reproduction steps or a small fixture;
- expected and actual behavior;
- logs — redacted fragments only.

## Privacy

Before posting, remove:

- tokens, passwords, keys, `.env`;
- private paths and project names;
- session ids, task ids, and knowledge ids;
- code fragments you cannot publish.

If unsure, rename the project to "project-a", round the numbers, and do not
attach code. For cases, aggregates are enough: acceptance, tokens, time,
language, and approximate project size.

## What we do with feedback

- Reproducible bugs get priority.
- Ideas without a problem statement ("make it pretty") are deferred: we need
  a scenario.
- Cases drive prioritization and, with permission, are published in
  anonymized form.

There is no SLA: the project is maintained in spare time. But every
reproducible bug will be looked at.
