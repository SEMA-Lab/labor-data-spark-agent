// Drives SparkACEHarness headless: one conversation per question, the local Spark model answers
// with the labor-data skill. Every engine event is logged, so the run is its own evidence.
//   node run_agent.mjs <harness dir> <workspace dir> <questions.json> <out dir>
// questions.json: [{"id": "Q01", "question": "..."}]
import os from 'node:os'
import path from 'node:path'
import fs from 'node:fs/promises'
import fsSync from 'node:fs'
import { pathToFileURL } from 'node:url'

const [harness, workspace, questionsFile, outDir] = process.argv.slice(2)
const { SparkACEHarness } = await import(pathToFileURL(path.join(harness, 'packages/core/src/index.js')).href)
const questions = JSON.parse(await fs.readFile(questionsFile, 'utf8'))
await fs.mkdir(outDir, { recursive: true })
await fs.mkdir(workspace, { recursive: true })
const dataDir = process.env.SPARKACEHARNESS_HOME || path.join(os.homedir(), '.sparkaceharness')
const engine = await SparkACEHarness.open({ dataDir, resourcesDir: path.join(harness, 'resources') })
const limit = Number(process.env.RUN_TIMEOUT_S || 600) * 1000
// QUESTION_PREFIX replaces the skill command, for a run without the skill.
const prefix = process.env.QUESTION_PREFIX ?? (process.env.NO_SKILL_COMMAND ? '' : '/skill:labor-data ')
// Unattended runs deny every approval the harness asks for (a shell command, a file write). The
// reading tools of the skill need none. Earlier runs approved them all: the model then used the
// shell to look around when it was stuck. APPROVE_ALL=1 brings that back.
// APPROVE_WORKSPACE=1 is the middle way, for a run without the skill: file reads inside the
// workspace are allowed, and so is a shell command that names no place outside the workspace, no
// network program and nothing that writes or deletes. It is a filter on the text of the command,
// not a sandbox: watch such a run. Every decision is logged with its reason.
const root = path.resolve(workspace).replace(/\\/g, '/').toLowerCase()
const inside = target => { const t = String(target).replace(/\\/g, '/').toLowerCase(); return !t.includes('..') && (t.startsWith(root + '/') || t === root || !/^([a-z]:|\/|~)/.test(t)) }
const REFUSED = [
  [/(^|[\s"'=(])(~|\$home|\$userprofile|%userprofile%|%appdata%|\/(c|d|e|home|users|mnt|etc|tmp|proc)\/)/i, 'a place outside the workspace'],
  [/\.\.(\/|\\|$)/, 'a parent folder'],
  [/\b(curl|wget|pip|pip3|conda|npm|npx|git|ssh|scp|ftp|nc|invoke-webrequest|start-process|powershell|cmd|reg|schtasks|net|taskkill|runas|sudo|chmod|chown|icacls)\b/i, 'a program that is not allowed'],
  [/\b(rm|rmdir|del|erase|mv|move|cp|copy|mkdir|touch|tee|dd|format|ln)\b(?!\s*\()/i, 'a command that writes or deletes'],
  [/\b(sed|perl|awk)\b[^|;&]*\s(-[a-z]*i\b|--in-place)/i, 'a command that edits a file in place'],
  [/(urllib|requests|httpx|socket|http:|https:|ftp:)/i, 'network access'],
  [/(\.write\(|write_text|write_bytes|to_csv|to_parquet|to_json|\bcopy\b[^;]*\bto\b|\bexport\b|os\.remove|os\.unlink|\.unlink\(|shutil|subprocess|os\.system|os\.popen|\beval\(|\bexec\(|open\([^)]*,\s*["'][wax+])/i, 'code that writes, deletes or starts programs'],
]
function judge(interaction) {
  let d = {}
  try { d = JSON.parse(interaction.details ?? '{}') } catch { /* not JSON: refused below */ }
  if (d.tool === 'read' && Array.isArray(d.targets)) return d.targets.every(inside) ? ['allow', 'read inside the workspace'] : ['deny', 'read outside the workspace']
  if (typeof d.path === 'string' && /read/i.test(interaction.title ?? '')) return inside(d.path) ? ['allow', 'read inside the workspace'] : ['deny', 'read outside the workspace']
  if (typeof d.command === 'string') {
    // Git Bash also writes the workspace as /d/folder: that is the same place, not another one.
    const msys = '/' + root[0] + root.slice(2)
    d.command = d.command.replace(new RegExp(msys.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'gi'), root)
    // Git Bash also takes /tmp, /d or / as places. Any path that starts at the root is refused,
    // except /dev/null and a piece of a path glued to a variable inside code (base + '/file').
    const rooted = d.command.replace(/\/dev\/null/g, ' ').replace(/\+\s*["']\/[^"']*["']/g, ' ')
    if (/(^|[\s"'=(;&|])\/([A-Za-z][\w.-]*)?(\/|[\s;&|"')]|$)/.test(rooted)) return ['deny', 'a place outside the workspace']
    if (/(^|[\s;&|(])(env|printenv|set)\b|\$(PATH|HOME|USERPROFILE|APPDATA|LOCALAPPDATA|TEMP|TMP)\b/i.test(d.command)) return ['deny', 'the environment of the machine']
    const absolute = d.command.match(/[A-Za-z]:[\\/][^\s"'|;&)]*/g) ?? []
    if (!absolute.every(inside)) return ['deny', 'a place outside the workspace']
    // A ">" outside quotes sends output to a file; inside quotes it is a comparison in SQL.
    const bare = d.command.replace(/"(?:[^"\\]|\\.)*"|'[^']*'/gs, ' ').replace(/2>\s*(&1|\/dev\/null)/g, ' ')
    if (/>/.test(bare)) return ['deny', 'output sent to a file']
    for (const [pattern, why] of REFUSED) if (pattern.test(d.command)) return ['deny', why]
    // A script the model wrote with the write tool is read and held to the same rules.
    for (const name of d.command.match(/[^\s"'|;&()]+\.(py|sh|ps1|bat|cmd|js)\b/gi) ?? []) {
      if (!/\.py$/i.test(name)) return ['deny', 'a script that is not Python']
      let code
      try { code = fsSync.readFileSync(path.resolve(workspace, name), 'utf8') } catch { return ['deny', 'a script that cannot be read'] }
      if (!(code.match(/[A-Za-z]:[\\/][^\s"'|;&)]*/g) ?? []).every(inside)) return ['deny', 'script: a place outside the workspace']
      for (const [pattern, why] of REFUSED) if (pattern.test(code)) return ['deny', 'script: ' + why]
    }
    return ['allow', 'shell command that stays in the workspace']
  }
  return ['deny', 'not a read and not a shell command']
}
const decisions = []
const decide = interaction => {
  if (interaction.kind !== 'permission') return null
  const [answer, why] = process.env.APPROVE_ALL ? ['allow', 'APPROVE_ALL'] : process.env.APPROVE_WORKSPACE ? judge(interaction) : ['deny', 'every approval is denied']
  decisions.push({ id: interaction.id, answer, why })
  return answer
}
try {
  for (const { id, question } of questions) {
    // A finished question is not run again, so an interrupted battery can be resumed.
    if (await fs.stat(path.join(outDir, id + '.json')).catch(() => null)) continue
    const conversation = await engine.createConversation({ workspace })
    const conversationId = conversation.id ?? conversation
    const log = [], started = Date.now()
    let text = '', timer
    const stop = new Promise(resolve => { timer = setTimeout(() => resolve('timeout'), limit) })
    const run = (async () => {
      for await (const event of engine.send({ conversationId, text: prefix + question, files: [] })) {
        if (/delta$/.test(event.type)) { text += event.delta ?? event.text ?? ''; continue }
        log.push({ t: Math.round((Date.now() - started) / 100) / 10, ...event })
        if (event.type === 'interaction.requested') engine.respond(event.interaction.id, decide(event.interaction))
      }
      return 'done'
    })()
    const outcome = await Promise.race([run, stop])
    clearTimeout(timer)
    if (outcome === 'timeout') { await engine.stop?.(conversationId); await run.catch(() => {}) }
    const record = { id, question, outcome, seconds: Math.round((Date.now() - started) / 100) / 10, streamed_text: text, approvals: decisions.splice(0), events: log }
    await fs.writeFile(path.join(outDir, id + '.json'), JSON.stringify(record, null, 1))
    console.log(id, outcome, record.seconds + 's', 'events', log.length, [...new Set(log.map(e => e.type))].join(','))
  }
} finally {
  await engine.close()
}
