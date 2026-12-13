import crypto from "node:crypto"
import fs from "node:fs"
import { createRequire } from "node:module"
import path from "node:path"

function parseArgs(argv) {
  const result = {}
  for (let index = 0; index < argv.length; index += 1) {
    const key = argv[index]
    if (!key.startsWith("--")) continue
    result[key.slice(2)] = argv[index + 1]
    index += 1
  }
  return result
}

const args = parseArgs(process.argv.slice(2))
if (!args.root || !args.out) {
  console.error("нужны --root и --out")
  process.exit(2)
}

const require = createRequire(import.meta.url)
let ts
try {
  ts = require(args["ts-module"] || "typescript")
} catch (error) {
  console.error(`typescript не найден: ${error.message}`)
  process.exit(3)
}

const root = path.resolve(args.root)
const out = path.resolve(args.out)
const SUFFIXES = [".ts", ".tsx", ".js", ".jsx"]
const SKIP = new Set([
  "node_modules",
  "dist",
  "build",
  "out",
  ".next",
  ".nuxt",
  "coverage",
  ".venv",
  "venv",
  ".git",
  "__pycache__",
  "fixtures",
])

function relative(file) {
  return path.relative(root, file).split(path.sep).join("/")
}

function moduleName(file) {
  return relative(file).replace(/\.(tsx?|jsx?)$/i, "")
}

function languageOf(file) {
  return /\.(ts|tsx)$/i.test(file) ? "typescript" : "javascript"
}

function hashFile(file) {
  return crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex")
}

function discover(dir, acc) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name.startsWith(".") && entry.name !== ".") continue
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      if (SKIP.has(entry.name)) continue
      discover(full, acc)
    } else if (SUFFIXES.includes(path.extname(entry.name))) {
      acc.push(full)
    }
  }
}

function findTsconfig(start) {
  const candidates = []
  function walk(dir, depth) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (entry.isDirectory()) {
        if (depth < 2 && !SKIP.has(entry.name) && !entry.name.startsWith(".")) {
          walk(path.join(dir, entry.name), depth + 1)
        }
      } else if (entry.name === "tsconfig.json") {
        candidates.push(path.join(dir, entry.name))
      }
    }
  }
  walk(start, 0)
  candidates.sort((a, b) => a.length - b.length)
  return candidates[0]
}

const files = []
const discovered = []
const rawSourceRoots = args["source-roots"]
let sourceRoots
if (rawSourceRoots) {
  sourceRoots = []
  for (const item of rawSourceRoots.split(path.delimiter)) {
    const value = item.trim()
    if (!value) continue
    const resolved = path.resolve(root, value)
    if (resolved !== root && !resolved.startsWith(root + path.sep)) continue
    if (!fs.existsSync(resolved)) continue
    if (!sourceRoots.includes(resolved)) sourceRoots.push(resolved)
  }
} else {
  sourceRoots = [root]
}
for (const sourceRoot of sourceRoots) {
  const stat = fs.statSync(sourceRoot)
  if (stat.isDirectory()) {
    discover(sourceRoot, discovered)
  } else if (SUFFIXES.includes(path.extname(sourceRoot))) {
    discovered.push(sourceRoot)
  }
}
files.push(...new Set(discovered))
files.sort()

const filesFile = args["files-file"]
let emit = null
if (filesFile) {
  const requested = JSON.parse(fs.readFileSync(filesFile, "utf8"))
  emit = new Set(
    requested.map((item) => path.resolve(root, item))
  )
}
function isEmit(file) {
  return emit === null || emit.has(path.resolve(file))
}

const compilerOptions = {
  allowJs: true,
  checkJs: false,
  noEmit: true,
  skipLibCheck: true,
  target: ts.ScriptTarget.ESNext,
  module: ts.ModuleKind.ESNext,
  moduleResolution:
    ts.ModuleResolutionKind.Bundler ?? ts.ModuleResolutionKind.NodeJs,
  jsx: ts.JsxEmit.Preserve,
  esModuleInterop: true,
  allowSyntheticDefaultImports: true,
  resolveJsonModule: true,
  forceConsistentCasingInFileNames: true,
}

const tsconfig = findTsconfig(root)
if (tsconfig) {
  const configFile = ts.readConfigFile(tsconfig, ts.sys.readFile)
  if (!configFile.error) {
    const parsed = ts.parseJsonConfigFileContent(
      configFile.config,
      ts.sys,
      path.dirname(tsconfig),
      compilerOptions,
      tsconfig
    )
    Object.assign(compilerOptions, parsed.options, {
      noEmit: true,
      allowJs: true,
      skipLibCheck: true,
    })
  }
}

const program = ts.createProgram({ rootNames: files, options: compilerOptions })
const checker = program.getTypeChecker()

const payload = {
  schema_version: 1,
  language: "typescript",
  adapter: "tsc",
  root,
  files: [],
  symbols: [],
  calls: [],
  relations: [],
  diagnostics: [],
  source_roots: sourceRoots.map((item) => relative(item) || "."),
  source_suffixes: SUFFIXES,
  watch_dirs: [],
  watch_names: [],
  note: `typescript ${ts.version}`,
}

const usedIds = new Map()
const declarationId = new Map()
const symbolId = new Map()
const emittedRelations = new Set()
const sourceFiles = program
  .getSourceFiles()
  .filter(
    (file) =>
      !file.isDeclarationFile &&
      !relative(file.fileName).startsWith("..") &&
      !file.fileName.includes(`${path.sep}node_modules${path.sep}`) &&
      SUFFIXES.includes(path.extname(file.fileName))
  )

function lineOf(sourceFile, node, end = false) {
  const position = end ? node.getEnd() : node.getStart(sourceFile)
  return sourceFile.getLineAndCharacterOfPosition(position).line + 1
}

function uniqueId(base) {
  const count = usedIds.get(base) || 0
  usedIds.set(base, count + 1)
  return count === 0 ? base : `${base}@${count + 1}`
}

function signatureOf(sourceFile, node, name) {
  if (ts.isFunctionLike(node)) {
    const params = (node.parameters || [])
      .map((parameter) => parameter.getText(sourceFile))
      .join(", ")
      .slice(0, 140)
    const returns = node.type ? `: ${node.type.getText(sourceFile).slice(0, 60)}` : ""
    return `${name}(${params})${returns}`.slice(0, 220)
  }
  if (ts.isClassDeclaration(node)) return `class ${name}`
  if (ts.isInterfaceDeclaration(node)) return `interface ${name}`
  if (ts.isEnumDeclaration(node)) return `enum ${name}`
  if (ts.isTypeAliasDeclaration(node)) return `type ${name}`
  return node.getText(sourceFile).split("{")[0].trim().slice(0, 220)
}

function modifiersOf(sourceFile, node) {
  return (node.modifiers || [])
    .map((modifier) => modifier.getText(sourceFile))
    .join(" ")
}

function addSymbol(sourceFile, node, nameNode, kind, context, callable) {
  const name = nameNode ? nameNode.getText(sourceFile) : "constructor"
  const module = moduleName(sourceFile.fileName)
  const container = context.container || ""
  const qualified = `${module}#${container ? `${container}.` : ""}${name}${callable ? "()" : ""}`
  const id = uniqueId(qualified)
  const symbol = {
    id,
    language: languageOf(sourceFile.fileName),
    kind,
    name,
    qualified_name: qualified,
    owner_id: context.ownerId,
    signature: signatureOf(sourceFile, node, name),
    file_path: relative(sourceFile.fileName),
    start_line: lineOf(sourceFile, node),
    end_line: lineOf(sourceFile, node, true),
    module,
    modifiers: modifiersOf(sourceFile, node) || null,
  }
  if (context.emit !== false) payload.symbols.push(symbol)
  declarationId.set(node, id)
  if (nameNode) {
    const found = checker.getSymbolAtLocation(nameNode)
    if (found) symbolId.set(found, id)
  }
  return symbol
}

function resolveSymbol(expression) {
  let symbol = checker.getSymbolAtLocation(expression)
  if (!symbol && ts.isPropertyAccessExpression(expression)) {
    symbol = checker.getSymbolAtLocation(expression.name)
  }
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) {
    try {
      symbol = checker.getAliasedSymbol(symbol)
    } catch {
      // оставляем исходный символ
    }
  }
  return symbol
}

function targetId(expression) {
  const symbol = resolveSymbol(expression)
  if (!symbol) return null
  const direct = symbolId.get(symbol)
  if (direct) return direct
  for (const declaration of symbol.declarations || []) {
    const found = declarationId.get(declaration)
    if (found) return found
  }
  return null
}

function isProjectFile(fileName) {
  const filePath = path.resolve(fileName)
  if (filePath !== root && !filePath.startsWith(root + path.sep)) return false
  const parts = path.relative(root, filePath).split(path.sep)
  return !parts.includes("node_modules")
}

function isExternalSymbol(symbol) {
  if (!symbol) return false
  const declarations = symbol.declarations || []
  if (declarations.length === 0) return false
  return declarations.every((declaration) => {
    const file = declaration.getSourceFile ? declaration.getSourceFile() : null
    if (!file) return false
    return !isProjectFile(file.fileName)
  })
}

function addUniqueRelation(sourceFile, from, to, kind, line, emit) {
  if (!emit || !from || !to || from === to) return
  const key = `${from}|${to}|${kind}`
  if (emittedRelations.has(key)) return
  emittedRelations.add(key)
  payload.relations.push({
    from_id: from,
    to_id: to,
    kind,
    file_path: relative(sourceFile.fileName),
    line,
  })
}

function addImportRelation(sourceFile, specifier, line, emit = true) {  if (!specifier || !emit) return
  const resolved = ts.resolveModuleName(
    specifier,
    sourceFile.fileName,
    compilerOptions,
    ts.sys
  ).resolvedModule
  if (!resolved) return
  const target = path.resolve(resolved.resolvedFileName)
  if (!target.startsWith(root + path.sep)) return
  if (target.includes(`${path.sep}node_modules${path.sep}`)) return
  payload.relations.push({
    from_id: `file:${relative(sourceFile.fileName)}`,
    to_id: `file:${relative(target)}`,
    kind: "import",
    file_path: relative(sourceFile.fileName),
    line,
  })
}

function walk(sourceFile, node, context) {
  let current = context

  const isContainer =
    ts.isClassDeclaration(node) ||
    ts.isInterfaceDeclaration(node) ||
    ts.isEnumDeclaration(node) ||
    ts.isModuleDeclaration(node)
  const isFunction =
    ts.isFunctionDeclaration(node) ||
    ts.isMethodDeclaration(node) ||
    ts.isMethodSignature(node) ||
    ts.isConstructorDeclaration(node) ||
    ts.isGetAccessorDeclaration(node) ||
    ts.isSetAccessorDeclaration(node)
  const isProperty =
    ts.isPropertyDeclaration(node) ||
    ts.isPropertySignature(node)
  const isVariable = ts.isVariableDeclaration(node)
  const isTypeAlias = ts.isTypeAliasDeclaration(node)
  const isEnumMember = ts.isEnumMember(node)

  if (isContainer || isFunction || isProperty || isVariable || isTypeAlias || isEnumMember) {
    let nameNode = node.name || null
    if (!nameNode && ts.isConstructorDeclaration(node)) nameNode = null
    if (isVariable && nameNode && !ts.isIdentifier(nameNode)) nameNode = null
    if (isVariable && !(context.ownerId === context.moduleId || context.inClass)) {
      nameNode = null
    }
    if (nameNode || ts.isConstructorDeclaration(node)) {
      let kind = "symbol"
      let callable = false
      if (ts.isClassDeclaration(node)) kind = "class"
      else if (ts.isInterfaceDeclaration(node)) kind = "interface"
      else if (ts.isEnumDeclaration(node)) kind = "enum"
      else if (ts.isEnumMember(node)) kind = "enum_member"
      else if (ts.isTypeAliasDeclaration(node)) kind = "type"
      else if (ts.isModuleDeclaration(node)) kind = "module"
      else if (ts.isConstructorDeclaration(node)) {
        kind = "constructor"
        callable = true
      } else if (ts.isMethodDeclaration(node) || ts.isMethodSignature(node)) {
        kind = "method"
        callable = true
      } else if (ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node)) {
        kind = "method"
        callable = true
      } else if (ts.isFunctionDeclaration(node)) {
        kind = "function"
        callable = true
      } else if (ts.isPropertyDeclaration(node) || ts.isPropertySignature(node)) {
        kind = "field"
        callable = Boolean(
          (node.type && ts.isFunctionLike(node.type)) ||
            (node.initializer &&
              (ts.isArrowFunction(node.initializer) ||
                ts.isFunctionExpression(node.initializer)))
        )
      } else if (isVariable) {
        const initializer = node.initializer
        const isFunction =
          initializer &&
          (ts.isArrowFunction(initializer) || ts.isFunctionExpression(initializer))
        kind = isFunction ? "function" : "variable"
        callable = Boolean(isFunction)
      }

      const symbol = addSymbol(
        sourceFile,
        node,
        nameNode,
        kind,
        context,
        callable
      )
      const name = symbol.name
      if (isContainer) {
        current = {
          ...context,
          callerId: symbol.id,
          ownerId: symbol.id,
          container: context.container ? `${context.container}.${name}` : name,
          inClass: true,
        }
      } else if (isFunction) {
        current = {
          ...context,
          callerId: symbol.id,
          ownerId: symbol.id,
          container: context.container
            ? `${context.container}.${name}`
            : name,
        }
      } else if ((isVariable || isProperty) && callable) {
        current = { ...context, callerId: symbol.id, ownerId: symbol.id }
      } else {
        current = { ...context, ownerId: context.ownerId, callerId: context.callerId }
      }

      if (ts.isClassDeclaration(node) || ts.isInterfaceDeclaration(node)) {
        for (const clause of node.heritageClauses || []) {
          const kind = clause.token === ts.SyntaxKind.ExtendsKeyword ? "extends" : "implements"
          for (const type of clause.types) {
            const found = targetId(type.expression)
            if (found) {
              if (current.emit !== false) {
                payload.relations.push({
                  from_id: symbol.id,
                  to_id: found,
                  kind,
                  file_path: relative(sourceFile.fileName),
                  line: lineOf(sourceFile, type),
                })
              }
            }
          }
        }
      }
    }
  }

  if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
    const callee = targetId(node.expression)
    const hint = node.expression.getText(sourceFile).slice(0, 160)
    let dispatch = null
    const symbol = resolveSymbol(node.expression)
    if (symbol) {
      const declarations = symbol.declarations || []
      if (
        declarations.some(
          (declaration) =>
            ts.isMethodSignature(declaration) ||
            (declaration.parent && ts.isInterfaceDeclaration(declaration.parent))
        )
      ) {
        dispatch = "interface"
      }
    }
    const position = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile))
    if (current.emit !== false) {
      const resolution = callee
        ? "exact"
        : isExternalSymbol(symbol)
          ? "external"
          : "unresolved"
      payload.calls.push({
        caller_id: current.callerId,
        callee_id: callee,
        callee_hint: callee ? null : hint,
        resolution,
        dispatch,
        file_path: relative(sourceFile.fileName),
        line: position.line + 1,
        column: position.character + 1,
      })
    }

    if (
      ts.isCallExpression(node) &&
      node.expression.getText(sourceFile) === "require" &&
      node.arguments.length === 1 &&
      ts.isStringLiteral(node.arguments[0])
    ) {
      addImportRelation(
        sourceFile,
        node.arguments[0].text,
        position.line + 1,
        current.emit !== false
      )
    }
  }

  if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
    const tagName = node.tagName
    const target = ts.isIdentifier(tagName)
      ? targetId(tagName)
      : ts.isPropertyAccessExpression(tagName)
        ? targetId(tagName)
        : null
    if (target) {
      addUniqueRelation(
        sourceFile,
        current.callerId,
        target,
        "renders",
        lineOf(sourceFile, node),
        current.emit !== false
      )
    }
  }

  if (
    ts.isCallExpression(node) &&
    ts.isIdentifier(node.expression) &&
    /^use[A-Z0-9]/.test(node.expression.text)
  ) {
    const target = targetId(node.expression)
    if (target) {
      addUniqueRelation(
        sourceFile,
        current.callerId,
        target,
        "hook",
        lineOf(sourceFile, node),
        current.emit !== false
      )
    }
  }

  if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
    addImportRelation(
      sourceFile,
      node.moduleSpecifier.text,
      lineOf(sourceFile, node),
      current.emit !== false
    )
  }
  if (ts.isExportDeclaration(node) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
    addImportRelation(
      sourceFile,
      node.moduleSpecifier.text,
      lineOf(sourceFile, node),
      current.emit !== false
    )
  }

  ts.forEachChild(node, (child) => walk(sourceFile, child, current))
}

for (const sourceFile of sourceFiles) {
  const module = moduleName(sourceFile.fileName)
  const moduleId = uniqueId(`${module}#__module__`)
  if (isEmit(sourceFile.fileName)) {
    payload.symbols.push({
      id: moduleId,
      language: languageOf(sourceFile.fileName),
      kind: "module",
      name: path.basename(module),
      qualified_name: module,
      owner_id: null,
      signature: null,
      file_path: relative(sourceFile.fileName),
      start_line: 1,
      end_line: sourceFile.getLineAndCharacterOfPosition(sourceFile.getEnd()).line + 1,
      module,
      modifiers: null,
    })
  }
  const context = {
    callerId: moduleId,
    ownerId: moduleId,
    moduleId,
    container: "",
    inClass: false,
    emit: isEmit(sourceFile.fileName),
  }
  walk(sourceFile, sourceFile, context)
  if (isEmit(sourceFile.fileName)) {
    for (const diagnostic of program.getSyntacticDiagnostics(sourceFile).slice(0, 10)) {
      const position = diagnostic.start
        ? sourceFile.getLineAndCharacterOfPosition(diagnostic.start)
        : null
      payload.diagnostics.push({
        level: "error",
        message: ts.flattenDiagnosticMessageText(diagnostic.messageText, " "),
        file: relative(sourceFile.fileName),
        line: position ? position.line + 1 : null,
      })
    }
  }
}

payload.files = files
  .filter((file) => isEmit(file))
  .map((file) => ({
    path: relative(file),
    language: languageOf(file),
    module: moduleName(file),
    hash: hashFile(file),
    size: fs.statSync(file).size,
  }))

fs.writeFileSync(out, JSON.stringify(payload))
