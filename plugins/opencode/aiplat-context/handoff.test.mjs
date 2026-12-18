import test from "node:test"
import assert from "node:assert/strict"
import {
  buildCompactionHandoff,
  packUsable,
  renderCompactionSummary,
  renderPack,
  renderTail,
} from "./handoff.js"

const strongPack = {
  must: {
    project: { language: "python", coverage: 1, resolution_rate: 0.2, stale: false },
    task: {
      id: "task_1",
      status: "running",
      goal: "Добавить endpoint",
      acceptance: "pytest tests/test_api.py -q",
      open_steps: [{ id: "s1", status: "pending", title: "Реализовать" }],
    },
  },
  decisions: [{ decision_id: "D-1", statement: "Не трогать NAS" }],
  files: [{ path: "src/api.py", why: "read" }],
  symbols: [{ id: "sym_1", why: "call" }],
  tests: ["tests/test_api.py"],
  gaps: [],
  budget: { estimated_tokens: 900 },
  quality: { degraded: false, reasons: [] },
}

test("packUsable rejects degraded", () => {
  const pack = { ...strongPack, quality: { degraded: true, reasons: ["must_exceeds_budget"] } }
  assert.deepEqual(packUsable(pack), { ok: false, reason: "degraded" })
})

test("packUsable rejects tiny empty pack", () => {
  const pack = {
    must: { task: null },
    decisions: [],
    files: [],
    budget: { estimated_tokens: 46 },
    quality: { degraded: false, reasons: [] },
  }
  assert.equal(packUsable(pack).ok, false)
})

test("packUsable accepts strong pack", () => {
  assert.deepEqual(packUsable(strongPack), { ok: true, reason: "" })
})

test("renderCompactionSummary keeps must-have", () => {
  const text = renderCompactionSummary(strongPack)
  assert.match(text, /Добавить endpoint/)
  assert.match(text, /pytest tests\/test_api\.py/)
  assert.match(text, /D-1/)
  assert.match(text, /src\/api\.py/)
})

test("renderTail takes last user messages from different shapes", () => {
  const messages = [
    { type: "user", text: "первое" },
    { type: "assistant", content: [{ type: "text", text: "ответ" }] },
    { type: "user", content: [{ type: "text", text: "второе" }] },
    { type: "user", parts: [{ type: "text", text: "третье" }] },
    { type: "user", text: "четвёртое" },
  ]
  const tail = renderTail(messages, { userLimit: 3, assistantLimit: 1 })
  assert.match(tail, /второе/)
  assert.match(tail, /третье/)
  assert.match(tail, /четвёртое/)
  assert.match(tail, /ответ/)
  assert.doesNotMatch(tail, /первое/)
})

test("renderTail includes tool actions and shell", () => {
  const messages = [
    {
      type: "assistant",
      content: [
        { type: "text", text: "правлю роутер" },
        {
          type: "tool",
          name: "edit",
          state: { status: "completed", input: { filePath: "backend/app/x.py" } },
        },
        {
          type: "tool",
          name: "shell",
          state: { status: "completed", input: { command: "pytest -q" } },
        },
      ],
    },
    { type: "shell", command: "../.venv/bin/python -m pytest", status: "exited", exit: 0 },
  ]
  const tail = renderTail(messages, { toolLimit: 2, shellLimit: 1 })
  assert.match(tail, /edit: backend\/app\/x\.py/)
  assert.match(tail, /pytest -q/)
  assert.match(tail, /shell: \.\.\/\.venv/)
})

test("renderTail respects maxChars", () => {
  const messages = [{ type: "user", text: "x".repeat(500) }]
  assert.ok(renderTail(messages, { maxChars: 80 }).length <= 80)
})

test("hybrid adds tail, deterministic does not", () => {
  const messages = [
    { type: "user", text: "не трогай NAS" },
    { type: "assistant", content: [{ type: "text", text: "понял" }] },
  ]
  const deterministic = buildCompactionHandoff(strongPack, messages, "deterministic")
  const hybrid = buildCompactionHandoff(strongPack, messages, "hybrid")
  assert.doesNotMatch(deterministic, /не трогай NAS/)
  assert.match(hybrid, /не трогай NAS/)
  assert.match(hybrid, /понял/)
})

test("renderPack prefers internal resolution rate", () => {
  const pack = {
    ...strongPack,
    must: {
      ...strongPack.must,
      project: {
        language: "python",
        coverage: 1,
        resolution_rate: 0.2,
        internal_resolution_rate: 0.85,
        stale: false,
      },
    },
  }
  const text = renderPack(pack)
  assert.match(text, /resolution 0\.85/)
})

test("renderPack includes task, files and tests", () => {
  const text = renderPack(strongPack)
  assert.match(text, /задача: task_1/)
  assert.match(text, /src\/api\.py/)
  assert.match(text, /tests\/test_api\.py/)
})
