import assert from "node:assert/strict"
import path from "node:path"
import test from "node:test"

import plugin, { resolveConfiguredRoot } from "./index.js"

function fakeContext() {
  const hooks = []
  return {
    hooks,
    location: { directory: process.cwd() },
    session: {
      get: async () => ({ directory: process.cwd() }),
      hook: async (name) => hooks.push(`session:${name}`),
      instructions: { entry: { put: async () => {} } },
    },
    tool: {
      hook: async (name) => hooks.push(`tool:${name}`),
    },
  }
}

test("плагин регистрируется под ожидаемым id", () => {
  assert.equal(plugin.id, "aiplat.context")
  assert.equal(typeof plugin.setup, "function")
})

test("setup без options.python не активирует хуки", async () => {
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

test("resolveConfiguredRoot: без root остаётся каталог сессии", () => {
  assert.equal(resolveConfiguredRoot({}), null)
  assert.equal(resolveConfiguredRoot({ root: "" }), null)
})

test("resolveConfiguredRoot: приводит root к абсолютному пути", () => {
  assert.equal(
    resolveConfiguredRoot({ root: "relative/project" }),
    path.resolve("relative/project")
  )
})

test("setup с недоступным options.root не активирует хуки", async () => {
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
