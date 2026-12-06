# Case 03: Kotlin without a compiler

[Русский](../03-kotlin.md) | English

## Problem

Java projects were indexed through the JDK Compiler API. That path does not
work for Kotlin: it needs the Kotlin compiler, tree-sitter, or separate build
infrastructure. Pulling a compiler into a local CLI was undesirable: install
and startup become heavy.

## What we did

A heuristic adapter for `.kt` and `.kts`:

- classes, objects, interfaces, functions, properties;
- `extends`/`implements`, imports;
- calls and partial symbol resolution;
- partial indexing: if one file fails to parse, the rest still enter the graph;
- polyglot: Kotlin + Java + Python + TypeScript in one index.

No external dependencies and no compiler.

## Result on a real project

| Metric | Value |
|---|---:|
| Files | 49 |
| Symbols | 543 |
| Calls | 1,235 |
| exact rate | 30.0% |
| Indexing time | 0.10 s |
| Project tests at the time | 207 |

`code_find_symbol`, `callers`, `callees`, and `trace` work on Kotlin code;
Java and Python in the same project did not break.

## Limitations

- This is not a compiler: no type attribution and no full call resolution.
  An `exact rate` of 30% means most edges remain `unresolved`/heuristic.
- Complex Kotlin (DSL, generics, context receivers) is parsed partially.
- Precise analysis still needs a compiler; the adapter provides a fast graph
  overview, not an IDE replacement.

## Takeaway

For a local tool, install speed and runtime matter more than 100% precision.
The heuristic covers navigation in a Kotlin project without pulling in a
compiler, and its limits are visible in the `exact rate` metric.
