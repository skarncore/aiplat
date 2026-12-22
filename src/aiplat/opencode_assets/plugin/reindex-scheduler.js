/**
 * Планировщик переиндексации: одна задача на каталог, без потери событий.
 *
 * Если правка пришла во время индексации, выставляется pending и после
 * завершения запускается ровно один дополнительный проход.
 */
export function createReindexScheduler({
  run,
  refresh,
  delay = 3000,
  log = console.error,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
}) {
  const states = new Map()

  function schedule(dir) {
    const state = states.get(dir) || {}
    if (state.running) {
      state.pending = true
      states.set(dir, state)
      return
    }
    if (state.timer) clearTimer(state.timer)
    state.timer = setTimer(async () => {
      state.running = true
      try {
        await run(dir)
        await refresh(dir)
      } catch (error) {
        log("[aiplat-context] reindex:", error?.message || error)
      } finally {
        state.running = false
        state.timer = undefined
        if (state.pending) {
          state.pending = false
          schedule(dir)
        }
      }
    }, delay)
    states.set(dir, state)
  }

  return { schedule, states }
}
