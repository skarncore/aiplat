import { Plugin } from "@opencode/plugin"
import { execFile } from "node:child_process"
import { statSync } from "node:fs"
import { appendFile, readFile } from "node:fs/promises"
import path from "node:path"
import { promisify } from "node:util"
import {
  buildCompactionHandoff,
  compact,
  packQuality,
  packUsable,
  renderCompactionSummary,
  renderPack,
} from "./handoff.js"
import { createReindexScheduler } from "./reindex-scheduler.js"

const execFileAsync = promisify(execFile)

export function resolveProjectRoot(options, baseDirectory) {
  if (!options || !options.root) return ""
  return path.resolve(baseDirectory, String(options.root))
}
const CODE_FILE = /\.(py|java|kt|kts|ts|tsx|js|jsx|go|rs|rb|php|cs|c|h|cc|cxx|hpp|hh|hxx)$/
const REINDEX_DELAY_MS = 3000
const BRIEF_TTL_MS = 60_000
const PACK_TTL_MS = 30 * 60_000

function renderBrief(data) {
  const index = data.index || {}
  const tasks = data.tasks || {}
  const counts = tasks.counts || {}
  const lines = []

  if (index.mode === "docs") {
    lines.push("aiplat: docs-only, граф кода не нужен")
    lines.push(
      "правило: граф не нужен; решение → memory_add; 3+ шага → task_create"
    )
  } else {
    const coverage =
      typeof index.coverage === "number" ? index.coverage.toFixed(2) : "?"
    const resolutionValue =
      typeof index.internal_resolution_rate === "number"
        ? index.internal_resolution_rate
        : index.resolution_rate
    const resolution =
      typeof resolutionValue === "number" ? resolutionValue.toFixed(2) : "?"
    lines.push(
      `aiplat: ${index.language || "?"}, файлов ${index.files || 0}, ` +
        `покрытие ${coverage}, resolution ${resolution}, ` +
        `stale ${index.stale ? "да" : "нет"}`
    )
    lines.push(
      "правило: ПЕРЕД read/grep/shell по коду — граф (code_find_symbol / " +
        "code_symbol_context / code_callers сервера aiplat-graph, напрямую); " +
        "read/grep только после ответа графа; решение → memory_add; " +
        "3+ шага → task_create"
    )
  }

  const taskCounts = Object.entries(counts)
    .map(([status, count]) => `${status} ${count}`)
    .join(", ")
  if (taskCounts) lines.push(`задачи: ${taskCounts}`)
  if (tasks.missing_results) {
    lines.push(`задач без результата: ${tasks.missing_results}`)
  }
  if (tasks.old_pending) {
    lines.push(`задач без движения >14 дней: ${tasks.old_pending}`)
  }
  for (const task of (tasks.active || []).slice(0, 2)) {
    lines.push(`- ${task.id} [${task.status}] ${compact(task.goal, 120)}`)
  }

  for (const decision of (data.decisions || []).slice(0, 3)) {
    lines.push(`решение ${decision.id || ""}: ${compact(decision.statement, 140)}`)
  }

  return lines.join("\n").slice(0, 1200)
}

export default Plugin.define({
  id: "aiplat.context",
  async setup(ctx) {
    const options = ctx.options || {}
    const requestedMode = String(options.compaction_mode || "model").toLowerCase()
    const compactionMode = ["model", "deterministic", "hybrid"].includes(
      requestedMode
    )
      ? requestedMode
      : "model"
    const python = options.python
    if (!python) {
      console.error("[aiplat-context] не задан options.python")
      return
    }

    const pythonpath = options.pythonpath || process.env.PYTHONPATH || ""
    const briefTimeout = Number(options.timeout || 8000)
    const reindexTimeout = Number(options.reindex_timeout || 120_000)
    const env = { ...process.env, PYTHONPATH: pythonpath }
    const rootOverride = resolveProjectRoot(options, ctx.location.directory)
    if (rootOverride) {
      try {
        if (!statSync(rootOverride).isDirectory()) {
          throw new Error("не каталог")
        }
      } catch (error) {
        // Не подменяем корень каталогом сессии: иначе плагин молча создаст
        // вторую БД и разойдётся с MCP, который закреплён за AIPLAT_ROOT.
        console.error(
          `[aiplat-context] options.root недоступен, плагин отключён: ${rootOverride}: ${
            error?.message || error
          }`
        )
        return
      }
    }

    /** @type {Map<string, {dir: string, text: string, at: number}>} */
    const cache = new Map()
    /** @type {Map<string, {dir: string, text: string, at: number}>} */
    const packCache = new Map()
    /** @type {Map<string, Set<string>>} */
    const journalSeen = new Map()

    async function runAiplat(dir, args, timeout = briefTimeout) {
      const { stdout } = await execFileAsync(
        python,
        ["-m", "aiplat.cli", "--root", dir, ...args],
        {
          cwd: dir,
          env,
          timeout,
          maxBuffer: 8 * 1024 * 1024,
          windowsHide: true,
        }
      )
      return stdout
    }

    async function runBrief(dir) {
      return JSON.parse(await runAiplat(dir, ["brief"]))
    }

    async function runPack(dir, sessionID, taskID, budget = 4000) {
      const args = [
        "context",
        "pack",
        "--session",
        sessionID,
        "--budget",
        String(budget),
      ]
      if (taskID) args.push("--task", taskID)
      return JSON.parse(await runAiplat(dir, args, 15_000))
    }

    async function sessionDirectory(sessionID) {
      // options.root пинит проект: сессия может быть открыта в другом каталоге.
      if (rootOverride) return rootOverride
      const cached = cache.get(sessionID)
      if (cached && cached.dir) return cached.dir
      const session = await ctx.session.get({ sessionID })
      return session && session.directory ? session.directory : ctx.location.directory
    }

    /** Режим компакции: глобальный, с переопределением из .aiplat/compaction.json. */
    async function projectCompactionMode(dir, fallback) {
      try {
        const raw = await readFile(
          path.join(dir, ".aiplat", "compaction.json"),
          "utf8"
        )
        const mode = String(JSON.parse(raw).mode || "").toLowerCase()
        if (["model", "deterministic", "hybrid"].includes(mode)) return mode
      } catch {
        // файла нет или он битый — используем глобальный режим
      }
      return fallback
    }

    /**
     * В OpenCode 2.1.x `ctx.session.instructions.entry` в plugin-контексте нет
     * (хотя он описан в документации), поэтому пишем entry через локальный
     * HTTP API сервиса. Если service.json недоступен, остаётся context-hook.
     */
    let serviceCache = null
    async function serviceEndpoint() {
      if (serviceCache && Date.now() - serviceCache.at < 60_000) {
        return serviceCache.value
      }
      const stateHome =
        process.env.XDG_STATE_HOME ||
        path.join(process.env.HOME || "", ".local", "state")
      try {
        const raw = await readFile(
          path.join(stateHome, "opencode", "service.json"),
          "utf8"
        )
        const { url, password } = JSON.parse(raw)
        const value = url && password ? { url, password } : null
        serviceCache = { value, at: Date.now() }
        return value
      } catch {
        serviceCache = { value: null, at: Date.now() }
        return null
      }
    }

    async function writeEntryViaHttp(sessionID, text) {
      const service = await serviceEndpoint()
      if (!service) return false
      const auth =
        "Basic " +
        Buffer.from(`opencode:${service.password}`).toString("base64")
      const response = await fetch(
        `${service.url}/api/experimental/session/${encodeURIComponent(sessionID)}/instructions/entries/aiplat`,
        {
          method: "PUT",
          headers: { "content-type": "application/json", authorization: auth },
          body: JSON.stringify({ value: text }),
          signal: AbortSignal.timeout(4000),
        }
      )
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return true
    }

    async function writeEntry(sessionID, text) {
      const entry = ctx.session.instructions?.entry
      if (entry?.put) {
        try {
          await entry.put({ sessionID, key: "aiplat", value: text })
          return
        } catch (error) {
          console.error("[aiplat-context] instructions:", error?.message || error)
        }
      }
      try {
        await writeEntryViaHttp(sessionID, text)
      } catch (error) {
        // context-hook ниже всё равно добавит карточку/pack в запрос.
        console.error("[aiplat-context] instructions http:", error?.message || error)
      }
    }

    function relativePath(dir, file) {
      if (!dir || !file) return null
      const resolved = path.isAbsolute(file) ? file : path.resolve(dir, file)
      const relative = path.relative(dir, resolved)
      if (!relative || relative.startsWith("..") || path.isAbsolute(relative)) {
        return null
      }
      return relative.split(path.sep).join("/")
    }

    async function journalFile(sessionID, dir, kind, file, summary) {
      const relative = relativePath(dir, file)
      if (!relative) return
      const seen = journalSeen.get(sessionID) || new Set()
      const key = `${kind}:${relative}`
      if (kind === "read" && seen.has(key)) return
      seen.add(key)
      journalSeen.set(sessionID, seen)
      try {
        await runAiplat(
          dir,
          [
            "context",
            "note",
            "--session",
            sessionID,
            "--kind",
            kind,
            "--ref",
            relative,
            "--summary",
            summary || "",
          ],
          4000
        )
      } catch (error) {
        console.error("[aiplat-context] journal:", error?.message || error)
      }
    }

    async function putBrief(sessionID, force = false) {
      try {
        const dir = await sessionDirectory(sessionID)
        if (!dir) return
        const pack = packCache.get(sessionID)
        if (pack && Date.now() - pack.at < PACK_TTL_MS) {
          await writeEntry(sessionID, pack.text)
          return
        }
        const cached = cache.get(sessionID)
        if (!force && cached && Date.now() - cached.at < BRIEF_TTL_MS) {
          return
        }
        const data = await runBrief(dir)
        const text = renderBrief(data)
        cache.set(sessionID, { dir, text, at: Date.now() })
        await writeEntry(sessionID, text)
      } catch (error) {
        console.error("[aiplat-context] brief:", error?.message || error)
      }
    }

    async function putPack(sessionID, dir, pack) {
      const text = renderPack(pack)
      packCache.set(sessionID, { dir, text, at: Date.now() })
      cache.set(sessionID, { dir, text, at: Date.now() })
      await writeEntry(sessionID, text)
    }

    /** Аналитика компакций: только метрики, без текста summary и секретов. */
    async function logCompaction(dir, data) {
      try {
        await appendFile(
          path.join(dir, ".aiplat", "compaction_events.jsonl"),
          JSON.stringify(data) + "\n",
          "utf8"
        )
      } catch (error) {
        console.error("[aiplat-context] compaction log:", error?.message || error)
      }
    }

    async function refreshDirectory(dir) {
      try {
        const data = await runBrief(dir)
        const text = renderBrief(data)
        for (const [sessionID, item] of cache) {
          if (item.dir !== dir) continue
          packCache.delete(sessionID)
          cache.set(sessionID, { dir, text, at: Date.now() })
          await writeEntry(sessionID, text)
        }
      } catch (error) {
        console.error("[aiplat-context] refresh:", error?.message || error)
      }
    }

    const reindexScheduler = createReindexScheduler({
      run: (dir) => runAiplat(dir, ["index"], reindexTimeout),
      refresh: refreshDirectory,
      delay: REINDEX_DELAY_MS,
    })

    function scheduleReindex(dir) {
      reindexScheduler.schedule(dir)
    }

    await ctx.session.hook("prompt", async (event) => {
      await putBrief(event.sessionID)
    })

    await ctx.tool.hook("execute.after", async (event, context) => {
      if (event.status !== "completed") return
      const sessionID = event.sessionID || context?.sessionID
      if (!sessionID) return
      const name = String(event.tool || "")
      const input = event.input || {}
      const dir = await sessionDirectory(sessionID)
      if (!dir) return

      const file = input.filePath || input.path || input.file || ""
      if (name === "read" && file) {
        void journalFile(sessionID, dir, "file", file, "read")
        return
      }
      if (name === "edit" || name === "write" || name === "patch") {
        if (file) void journalFile(sessionID, dir, "file", file, name)
        if (CODE_FILE.test(file)) scheduleReindex(dir)
        return
      }

      if (name.includes("aiplat")) {
        // Не запускаем CLI на каждый вызов: помечаем карточку устаревшей.
        // Она пересоберётся на следующем промпте через prompt-hook.
        cache.delete(sessionID)
      }
    })

    await ctx.session.hook("compaction", async (event) => {
      const sessionID = event.sessionID
      try {
        const dir = await sessionDirectory(sessionID)
        if (!dir) return
        const mode = await projectCompactionMode(dir, compactionMode)
        const brief = await runBrief(dir)
        const taskID = ((brief.tasks || {}).active || [])[0]?.id || ""
        let pack = await runPack(dir, sessionID, taskID, 4000)
        let quality = packQuality(pack)
        if (quality.degraded) {
          const wider = await runPack(dir, sessionID, taskID, 8000)
          pack = wider
          quality = packQuality(wider)
        }

        let summary = ""
        let fallback = ""
        let packAsEntry = true
        if (mode === "model") {
          // Старое поведение: подменяем только если pack degraded.
          if (quality.degraded) {
            summary = renderCompactionSummary(pack)
            event.result = { summary }
          }
        } else {
          // Положительный гейт: не подменяем модельную summary пустым pack.
          const usable = packUsable(pack)
          if (usable.ok) {
            summary = buildCompactionHandoff(pack, event.messages, mode)
            event.result = { summary }
          } else {
            fallback = usable.reason
            // Непригодный pack не должен затирать карточку проекта в
            // instructions.entry на PACK_TTL_MS: после fallback пишем brief.
            packAsEntry = false
            console.error(
              `[aiplat-context] compaction: fallback to model (${usable.reason})`
            )
          }
        }
        const args = [
          "context",
          "checkpoint",
          "--session",
          sessionID,
          "--summary",
          `auto compaction checkpoint${event.reason ? `: ${event.reason}` : ""}`,
          "--state",
          JSON.stringify({
            pack,
            quality,
            reason: event.reason || "compaction",
            mode,
            summary_chars: summary.length,
            fallback,
          }),
        ]
        if (taskID) args.push("--task", taskID)
        let checkpointID = ""
        try {
          const output = await runAiplat(dir, args, 20_000)
          checkpointID = JSON.parse(output).id || ""
        } catch (error) {
          console.error("[aiplat-context] checkpoint:", error?.message || error)
        }
        if (packAsEntry) {
          await putPack(sessionID, dir, pack)
        } else {
          // fallback: возвращаем в entry обычную карточку проекта
          packCache.delete(sessionID)
          await putBrief(sessionID, true)
        }
        await logCompaction(dir, {
          at: Date.now(),
          session_id: sessionID,
          checkpoint_id: checkpointID,
          mode,
          reason: event.reason || "compaction",
          task_id: taskID,
          pack_tokens: Number((pack.budget || {}).estimated_tokens || 0),
          files: (pack.files || []).length,
          decisions: (pack.decisions || []).length,
          symbols: (pack.symbols || []).length,
          degraded: quality.degraded,
          quality_reasons: quality.reasons,
          fallback,
          summary_chars: summary.length,
        })
      } catch (error) {
        console.error("[aiplat-context] compaction:", error?.message || error)
      }
    })

    // Резервный путь: если instructions.entry не сработал, карточка или
    // context pack попадают в системные инструкции запроса.
    await ctx.session.hook("context", (event) => {
      const item = packCache.get(event.sessionID) || cache.get(event.sessionID)
      if (!item || !item.text) return
      const system = event.system || []
      const already = system.some(
        (part) => typeof part?.text === "string" && part.text.includes("aiplat")
      )
      if (!already) system.push({ type: "text", text: item.text })
    })
  },
})
