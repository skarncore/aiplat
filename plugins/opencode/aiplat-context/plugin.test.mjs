import assert from "node:assert/strict"
import path from "node:path"
import test from "node:test"

import plugin from "./index.js"

test("плагин загружается и объявляет контракт", () => {
  assert.equal(plugin.id, "aiplat.context")
  assert.equal(typeof plugin.setup, "function")
})

test("setup без options.python не падает и не продолжает инициализацию", async () => {
  const original = console.error
  const messages = []
  console.error = (message) => messages.push(String(message))
  try {
    await plugin.setup({ options: {} })
  } finally {
    console.error = original
  }
  assert.ok(messages.some((line) => line.includes("options.python")))
})

test("options.root пинит каталог проекта", async () => {
  const { resolveProjectRoot } = await import("./index.js")
  assert.equal(resolveProjectRoot({ root: "/pinned" }, "/cwd"), "/pinned")
  assert.equal(resolveProjectRoot({ root: "repo" }, "/cwd"), "/cwd/repo")
  assert.equal(resolveProjectRoot({}, "/cwd"), "")
})

function fakeContext() {
  const hooks = []
  return {
    hooks,
    location: { directory: process.cwd() },
    session: {
      get: async () => ({ directory: process.cwd() }),
      hook: async (name) => hooks.push(`session:${name}`),
    },
    tool: {
      hook: async (name) => hooks.push(`tool:${name}`),
    },
  }
}

test("setup с недоступным options.root отключает плагин", async () => {
  const ctx = fakeContext()
  const original = console.error
  const messages = []
  console.error = (message) => messages.push(String(message))
  try {
    await plugin.setup({
      ...ctx,
      options: {
        python: process.execPath,
        root: path.join(process.cwd(), "does-not-exist-aiplat"),
      },
    })
  } finally {
    console.error = original
  }
  assert.equal(ctx.hooks.length, 0)
  assert.ok(messages.some((line) => line.includes("options.root")))
})

test("setup с существующим options.root активирует хуки", async () => {
  const ctx = fakeContext()
  await plugin.setup({
    ...ctx,
    options: { python: process.execPath, root: process.cwd() },
  })
  assert.deepEqual(ctx.hooks, [
    "session:prompt",
    "tool:execute.after",
    "session:compaction",
    "session:context",
  ])
})
