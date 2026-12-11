import assert from "node:assert/strict"
import test from "node:test"

import { createReindexScheduler } from "./reindex-scheduler.js"

function fakeTimers() {
  const timers = []
  return {
    timers,
    setTimer(fn) {
      timers.push(fn)
      return fn
    },
    clearTimer(fn) {
      const index = timers.indexOf(fn)
      if (index >= 0) timers.splice(index, 1)
    },
  }
}

test("повторный schedule до срабатывания таймера схлопывается", () => {
  const { timers, setTimer, clearTimer } = fakeTimers()
  const scheduler = createReindexScheduler({
    run: async () => {},
    refresh: async () => {},
    setTimer,
    clearTimer,
  })

  scheduler.schedule("/project")
  scheduler.schedule("/project")

  assert.equal(timers.length, 1)
})

test("правка во время индексации запускает ровно один повтор", async () => {
  const { timers, setTimer, clearTimer } = fakeTimers()
  const runs = []
  let releaseFirst
  const scheduler = createReindexScheduler({
    run: async (dir) => {
      runs.push(dir)
      if (runs.length === 1) {
        await new Promise((resolve) => {
          releaseFirst = resolve
        })
      }
    },
    refresh: async () => {},
    setTimer,
    clearTimer,
  })

  scheduler.schedule("/project")
  const first = timers.shift()
  const firstRun = first()

  scheduler.schedule("/project")
  scheduler.schedule("/project")
  scheduler.schedule("/project")

  releaseFirst()
  await firstRun
  await Promise.resolve()

  assert.equal(runs.length, 1)
  assert.equal(timers.length, 1)

  const second = timers.shift()
  await second()

  assert.equal(runs.length, 2)
})
