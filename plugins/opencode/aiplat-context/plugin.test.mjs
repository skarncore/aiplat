import assert from "node:assert/strict"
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
