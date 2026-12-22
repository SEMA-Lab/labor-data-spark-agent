// Drives SparkACEHarness headless: one conversation per question, the local Spark model answers
// with the labor-data skill. Every engine event is logged, so the run is its own evidence.
//   node run_agent.mjs <harness dir> <workspace dir> <questions.json> <out dir>
// questions.json: [{"id": "Q01", "question": "..."}]
import os from 'node:os'
import path from 'node:path'
import fs from 'node:fs/promises'
import { pathToFileURL } from 'node:url'

const [harness, workspace, questionsFile, outDir] = process.argv.slice(2)
const { SparkACEHarness } = await import(pathToFileURL(path.join(harness, 'packages/core/src/index.js')).href)
const questions = JSON.parse(await fs.readFile(questionsFile, 'utf8'))
await fs.mkdir(outDir, { recursive: true })
await fs.mkdir(workspace, { recursive: true })
const dataDir = process.env.SPARKACEHARNESS_HOME || path.join(os.homedir(), '.sparkaceharness')
const engine = await SparkACEHarness.open({ dataDir, resourcesDir: path.join(harness, 'resources') })
const limit = Number(process.env.RUN_TIMEOUT_S || 600) * 1000
const prefix = process.env.NO_SKILL_COMMAND ? '' : '/skill:labor-data '
try {
  for (const { id, question } of questions) {
    const conversation = await engine.createConversation({ workspace })
    const conversationId = conversation.id ?? conversation
    const log = [], started = Date.now()
    let text = '', timer
    const stop = new Promise(resolve => { timer = setTimeout(() => resolve('timeout'), limit) })
    const run = (async () => {
      for await (const event of engine.send({ conversationId, text: prefix + question, files: [] })) {
        if (/delta$/.test(event.type)) { text += event.delta ?? event.text ?? ''; continue }
        log.push({ t: Math.round((Date.now() - started) / 100) / 10, ...event })
        if (event.type === 'interaction.requested') engine.respond(event.interaction.id, 'allow')
      }
      return 'done'
    })()
    const outcome = await Promise.race([run, stop])
    clearTimeout(timer)
    if (outcome === 'timeout') { await engine.stop?.(conversationId); await run.catch(() => {}) }
    const record = { id, question, outcome, seconds: Math.round((Date.now() - started) / 100) / 10, streamed_text: text, events: log }
    await fs.writeFile(path.join(outDir, id + '.json'), JSON.stringify(record, null, 1))
    console.log(id, outcome, record.seconds + 's', 'events', log.length, [...new Set(log.map(e => e.type))].join(','))
  }
} finally {
  await engine.close()
}
