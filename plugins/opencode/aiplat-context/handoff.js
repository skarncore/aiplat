// Чистые функции handoff: тестируются без OpenCode SDK.

export function compact(value, limit = 160) {
  const text = String(value || "").replace(/\s+/g, " ").trim()
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text
}

export function packQuality(pack) {
  const quality = pack.quality || {}
  return {
    degraded: Boolean(quality.degraded),
    reasons: quality.reasons || [],
  }
}

/**
 * Положительный гейт: можно ли заменять модельную summary детерминированной.
 * Защищает от пустого/слабого pack (как было до backfill).
 */
export function packUsable(pack, minTokens = 300) {
  if (packQuality(pack).degraded) {
    return { ok: false, reason: "degraded" }
  }
  const task = (pack.must || {}).task
  const files = pack.files || []
  const decisions = pack.decisions || []
  const tokens = Number((pack.budget || {}).estimated_tokens || 0)
  if (!task && files.length < 3 && decisions.length < 2) {
    return { ok: false, reason: "too_little_state" }
  }
  if (tokens < minTokens) {
    return { ok: false, reason: "tiny_pack" }
  }
  return { ok: true, reason: "" }
}

export function renderCompactionSummary(pack) {
  const lines = ["aiplat compaction handoff"]
  const task = (pack.must || {}).task
  if (task) {
    lines.push(`задача: ${task.id} [${task.status}] ${compact(task.goal, 180)}`)
    if (task.acceptance) lines.push(`приёмка: ${compact(task.acceptance, 220)}`)
    for (const step of (task.open_steps || []).slice(0, 6)) {
      lines.push(`- открытый шаг ${step.id} [${step.status}] ${compact(step.title, 120)}`)
    }
  } else {
    lines.push("задача: не задана")
  }
  for (const decision of (pack.decisions || []).slice(0, 5)) {
    lines.push(`решение ${decision.decision_id || decision.id}: ${compact(decision.statement, 180)}`)
  }
  for (const file of (pack.files || []).slice(0, 6)) {
    lines.push(`файл ${file.path} (${file.why || "?"})`)
  }
  for (const symbol of (pack.symbols || []).slice(0, 8)) {
    lines.push(`символ ${symbol.id} (${symbol.why || "?"})`)
  }
  for (const gap of (pack.gaps || []).slice(0, 6)) {
    lines.push(`gap: ${compact(gap, 180)}`)
  }
  lines.push("код не пересказывать: читать с диска по file:line")
  lines.push("состояние сохранено в aiplat context checkpoint")
  return lines.join("\n").slice(0, 3500)
}

function messageText(message) {
  if (!message) return ""
  if (typeof message.text === "string") return message.text
  const content = message.content
  if (typeof content === "string") return content
  if (Array.isArray(content)) {
    return content
      .map((part) => (part && typeof part.text === "string" ? part.text : ""))
      .join(" ")
  }
  if (Array.isArray(message.parts)) {
    return message.parts
      .map((part) => (part && typeof part.text === "string" ? part.text : ""))
      .join(" ")
  }
  return ""
}

/** Последние сообщения пользователя — чтобы не терять нюансы и ограничения. */
export function renderTail(messages, options = {}) {
  const {
    userLimit = 3,
    userWidth = 400,
    assistantLimit = 2,
    assistantWidth = 300,
    toolLimit = 6,
    toolWidth = 140,
    shellLimit = 2,
    shellWidth = 140,
    syntheticLimit = 1,
    syntheticWidth = 200,
    maxChars = 3000,
  } = options

  const users = []
  const assistants = []
  const tools = []
  const shells = []
  const synthetics = []

  for (const message of messages || []) {
    const type = message && (message.type || message.role)
    if (!type) continue
    if (type === "user") {
      const text = messageText(message)
      if (text) users.push(compact(text, userWidth))
    } else if (type === "assistant") {
      const text = assistantText(message)
      if (text) assistants.push(compact(text, assistantWidth))
      for (const tool of toolParts(message)) tools.push(compact(tool, toolWidth))
    } else if (type === "shell") {
      shells.push(compact(shellLine(message), shellWidth))
    } else if (type === "synthetic") {
      const text = messageText(message)
      if (text) synthetics.push(compact(text, syntheticWidth))
    }
  }

  const lines = []
  const tailUsers = users.slice(-userLimit)
  if (tailUsers.length) {
    lines.push("последние сообщения пользователя:")
    lines.push(...tailUsers.map((item) => `- ${item}`))
  }
  const tailAssistants = assistants.slice(-assistantLimit)
  if (tailAssistants.length) {
    lines.push("последние ответы агента:")
    lines.push(...tailAssistants.map((item) => `- ${item}`))
  }
  const tailTools = tools.slice(-toolLimit)
  if (tailTools.length) {
    lines.push("последние действия инструментов:")
    lines.push(...tailTools.map((item) => `- ${item}`))
  }
  const tailShells = shells.slice(-shellLimit)
  if (tailShells.length) {
    lines.push("последние shell-команды:")
    lines.push(...tailShells.map((item) => `- ${item}`))
  }
  const tailSynthetic = synthetics.slice(-syntheticLimit)
  if (tailSynthetic.length) {
    lines.push("последние фоновые события:")
    lines.push(...tailSynthetic.map((item) => `- ${item}`))
  }
  return lines.join("\n").slice(0, maxChars)
}

function assistantText(message) {
  const parts = message && message.content
  if (!Array.isArray(parts)) return messageText(message)
  return parts
    .filter((part) => part && part.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join(" ")
}

function toolParts(message) {
  const parts = message && message.content
  if (!Array.isArray(parts)) return []
  const result = []
  for (const part of parts) {
    if (!part || part.type !== "tool") continue
    const state = part.state || {}
    const input = state.input || {}
    const target =
      input.filePath || input.path || input.file || input.command || input.query || ""
    const status = state.status || "?"
    result.push(
      `${part.name || "tool"}${target ? `: ${compact(target, 100)}` : ""} [${status}]`
    )
  }
  return result
}

function shellLine(message) {
  const status = message.status || "?"
  const exit = message.exit !== undefined ? ` exit=${message.exit}` : ""
  return `shell: ${compact(message.command || "", 100)} [${status}${exit}]`
}

export function buildCompactionHandoff(pack, messages, mode) {
  const base = renderCompactionSummary(pack)
  if (mode !== "hybrid") return base
  const tail = renderTail(messages)
  if (!tail) return base
  return `${base}\n\n${tail}`.slice(0, 5000)
}

export function renderPack(pack) {
  const lines = ["aiplat context pack"]
  const project = (pack.must || {}).project || {}
  if (project.language) {
    const resolution =
      project.internal_resolution_rate ?? project.resolution_rate ?? "?"
    lines.push(
      `проект: ${project.language}, coverage ${project.coverage ?? "?"}, ` +
        `resolution ${resolution}, stale ${project.stale ? "да" : "нет"}`
    )
  }
  const task = (pack.must || {}).task
  if (task) {
    lines.push(`задача: ${task.id} [${task.status}] ${compact(task.goal, 140)}`)
    if (task.acceptance) lines.push(`приёмка: ${compact(task.acceptance, 180)}`)
    for (const step of (task.open_steps || []).slice(0, 4)) {
      lines.push(`- шаг ${step.id} [${step.status}] ${compact(step.title, 100)}`)
    }
  }
  for (const decision of (pack.decisions || []).slice(0, 4)) {
    lines.push(`решение ${decision.decision_id || decision.id}: ${compact(decision.statement, 140)}`)
  }
  for (const file of (pack.files || []).slice(0, 5)) {
    lines.push(`файл ${file.path} (${file.why || "?"})`)
  }
  for (const symbol of (pack.symbols || []).slice(0, 6)) {
    lines.push(`символ ${symbol.id} (${symbol.why || "?"})`)
  }
  for (const test of (pack.tests || []).slice(0, 3)) {
    lines.push(`тест ${compact(test, 120)}`)
  }
  for (const gap of (pack.gaps || []).slice(0, 4)) {
    lines.push(`gap: ${compact(gap, 160)}`)
  }
  const quality = packQuality(pack)
  if (quality.degraded) {
    lines.push(`quality: degraded (${quality.reasons.join(", ")})`)
  }
  lines.push("код не пересказывать: читать с диска по file:line")
  return lines.join("\n").slice(0, 1800)
}
