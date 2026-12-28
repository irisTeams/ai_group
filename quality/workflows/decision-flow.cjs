// node quality/workflows/decision-flow.cjs [--dev | <desktop-resources>] [--deepseek] [--screenshot]
// Default: dist/windows/win-unpacked/resources. --dev uses packages/workspace/dist
// and apps/desktop/service.py. Model and search requests use local fixtures.
const assert = require('node:assert/strict')
const crypto = require('node:crypto')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const readline = require('node:readline')
const { root, workspace, desktopResources, python, desktopService, playwright } = require('./locations.cjs')
const { chromium, expect, request } = playwright

const resources = path.resolve(process.argv.slice(2).find(value => !value.startsWith('--')) || desktopResources)
const { searchFixture } = require('./search-fixture.cjs')
const forceFallback = process.argv.includes('--deepseek')
const development = process.argv.includes('--dev')
const frontend = development ? path.join(workspace, 'dist') : path.join(resources, 'frontend')
const api = development ? python : path.join(resources, 'backend', 'ai-group-api.exe')
const calls = [], queries = []
const noLeak = []
const owners = new Map()
// Distinct phrases identify which arguments reached each model.
const discussion = {
  one: {
    proposal: '暂缓报名，先取得包含材料费的完整报价。',
    challenge: '如果占位需要支付不可退的订金，怎样避免损失？',
    response: '可以免费预约，确认总价之前不付款。',
  },
  two: {
    proposal: '若名额紧张，可以先预约，再核实材料费。',
    challenge: '如果能免费保留名额，是否还需要等报价再预约？',
    response: '只在对方书面确认可以免费取消时预约。',
  },
}
function modelResult(input) {
  const system = input.messages[0].content
  const text = input.messages.map(message => message.content).join('\n')
  const local = /"id":\s*"(D[a-f0-9]{12})"/.exec(text)?.[1]
  const online = /"id":\s*"(W[a-f0-9]{12})"/.exec(text)?.[1]
  function respond(phase, value) {
    calls.push({ phase, model: input.model, hasMemory: text.includes('蓝桉'), hasDocument: text.includes('4173'),
      hasWeb: text.includes('材料另付'), local, online,
      hasSchedule: text.includes('周日阅读班 09:30'), hasRemovedFile: text.includes('临时报价 9765 元'),
      saw: Object.values(discussion).flatMap(item => Object.values(item)).filter(phrase => text.includes(phrase)) })
    return value
  }
  if (!input.stream && system.includes('"memories"')) {
    const payload = JSON.parse(input.messages.at(-1).content)
    assert.ok(['personal', 'project'].includes(payload.scope))
    assert.ok(payload.user_messages.length > 0)
    assert.ok(payload.user_messages.every(row => row.id && typeof row.content === 'string'))
    assert.ok(Array.isArray(payload.existing_topics))
    return respond('memory', '{"memories":[]}')
  }
  if (input.stream && input.messages.at(-1).content.includes('最终确认的预算和上课时间')) {
    const revised = text.match(/总预算改为 (\d+) 元，必须在(周.)上课/)
    return respond('follow-up', revised
      ? '更正后的预算是 **' + Number(revised[1]).toLocaleString('en-US') + ' 元**，上课时间限定在 **' + revised[2] + '**。'
        + (text.includes('4200 元') ? '之前的 4,200 元已经作废。' : '') + '先确认开课日期和所有必付费用，再决定是否报名。'
      : '当前资料不足以确认更正后的预算，请补充。')
  }
  if (!input.stream) {
    assert.ok(system.includes('"queries"'), 'Unexpected non-streaming request')
    return respond('plan', JSON.stringify({ queries: ['课程材料费 公开说明 ' + input.model] }))
  }
  if (system.includes('「提案层」')) {
    const prefix = /\[(P\d+)-C1\|事实\]/.exec(system)?.[1]
    owners.set(input.model, prefix + '-C1')
    return respond('proposal', '[' + prefix + '-C1|建议] ' + discussion[input.model].proposal + ' [' + local + ']')
  }
  if (system.includes('唯一一次作者回应')) {
    return respond('response', '[回应 ' + owners.get(input.model) + '|修订] ' + discussion[input.model].response)
  }
  if (system.includes('「辩论层」')) {
    const peer = [...owners.keys()].find(name => name !== input.model)
    return respond('review', '[质疑 ' + owners.get(peer) + '] ' + discussion[input.model].challenge)
  }
  return respond('final', '蓝桉，**先询问材料费上限，拿到书面报价后再付款。**\n\n'
    + '课程标价为 4,173 元 [' + local + ']，公开说明写明材料另付 [' + online + ']。'
    + '按你 5,000 元的预算，材料和其他必付项目合计最多还能花 **827 元**。\n\n'
    + '**现在可以做什么**\n\n'
    + '1. 请招生老师列出全部必付费用，并写明退订条件。\n'
    + '2. 如果能免费保留名额且随时取消，可以先预约。如果需要付不可退的订金，就等报价。\n'
    + '3. 总价在预算内再报名。若超过 5,000 元，优先比较含教材的替代课程。')
}
async function provider(req, res) {
  const parts = []
  for await (const item of req) parts.push(item)
  const body = JSON.parse(Buffer.concat(parts))
  noLeak.push(!req.headers['x-ai-group-desktop'])
  const text = modelResult(body)
  const base = { id: 'loopback', created: 1, model: body.model }
  const usage = { prompt_tokens: 90, completion_tokens: 30, total_tokens: 120 }
  if (!body.stream) {
    res.writeHead(200, { 'Content-Type': 'application/json' })
    return res.end(JSON.stringify({ ...base, object: 'chat.completion', usage,
      choices: [{ index: 0, message: { role: 'assistant', content: text }, finish_reason: 'stop' }] }))
  }
  res.writeHead(200, { 'Content-Type': 'text/event-stream' })
  const send = (delta, stop) => res.write('data: ' + JSON.stringify({ ...base, object: 'chat.completion.chunk',
    choices: [{ index: 0, delta, finish_reason: stop ? 'stop' : null }], usage: stop ? usage : undefined }) + '\n\n')
  send({ role: 'assistant', content: text.slice(0, 8) })
  send({ content: text.slice(8) })
  send({}, true)
  res.end('data: [DONE]\n\n')
}
async function start(folder, token, env = {}) {
  const child = spawn(api, development ? [desktopService] : [], { cwd: folder, windowsHide: true, env: {
    ...process.env, ...env, AI_GROUP_DESKTOP_TOKEN: token, AI_GROUP_DESKTOP_DATA: folder,
    PYTHONUTF8: '1', PYTHONUNBUFFERED: '1', NO_PROXY: 'localhost,127.0.0.1',
  } })
  child.stderr.pipe(process.stderr)
  const exited = once(child, 'exit')
  const ready = readline.createInterface({ input: child.stdout })
  const timeout = setTimeout(() => child.kill(), 80000)
  try {
    for await (const line of ready) {
      if (!line.startsWith('AI_GROUP_READY ')) continue
      const { port } = JSON.parse(line.slice('AI_GROUP_READY '.length))
      return { origin: 'http://127.0.0.1:' + port, stop: async () => {
        child.stdin.end()
        const deadline = setTimeout(() => child.kill(), 18000)
        try { assert.equal((await exited)[0], 0) } finally { clearTimeout(deadline) }
      } }
    }
    throw new Error('The packaged API did not start')
  } finally {
    clearTimeout(timeout)
  }
}
async function seed(apiRequest, base) {
  const post = (url, data) => apiRequest.post(url, { data }).then(reply => reply.json())
  const provider = await post('/api/models/providers', { name: 'Ollama', api_base: base + '/v1' })
  const modelIds = []
  for (const name of ['one', 'two']) {
    const model = await post('/api/models/configs', { name: name === 'one' ? '模型甲' : '模型乙', model_name: name, enabled: true,
      api_key: '', provider_id: provider.id, api_base: base + '/v1', context_window: 65536 })
    modelIds.push(model.id)
  }
  const defaults = await (await apiRequest.get('/api/research/settings')).json()
  assert.deepEqual(defaults, { ready: true, deepseek_enabled: false, has_api_key: false })
  if (forceFallback) {
    await apiRequest.put('/api/research/settings', { data: { deepseek_enabled: true, api_key: 'fixture-only' } })
  }
  await post('/api/memory/items', { scope_key: 'personal', topic: '称呼', content: '请叫我蓝桉' })
  const kb = await post('/api/knowledge/bases', { name: '课程资料' })
  const documents = '/api/knowledge/bases/' + kb.id
  await apiRequest.post(documents + '/upload', { multipart: {
    file: { name: 'cost.txt', mimeType: 'text/plain', buffer: Buffer.from('课程费用为 4173 元，材料未计入。') },
  } })
  await expect.poll(async () => (await (await apiRequest.get(documents + '/documents')).json()).items[0].stage).toBe('ready')
  return post('/api/sessions/', { title: '课程报名讨论', model_ids: modelIds })
}
async function check(page, session, apiRequest, entry = '/') {
  const button = name => page.getByRole('button', { name, exact: true })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(entry)
  await button('选择参考知识库').click()
  await page.getByRole('checkbox', { name: /课程资料/ }).check()
  await button('使用 1 个知识库').click()
  await button('选择模型').click()
  await button('由模型乙汇总').click()
  await button('完成').click()
  await page.getByRole('switch', { name: '联网搜索', exact: true }).click()
  await page.getByLabel('消息', { exact: true }).fill('这门课我最多能花 5000 元。请对照课程资料和最新收费说明，判断现在该不该报名。')
  const receipt = page.waitForResponse('**/api/discussion/start')
  await button('发送消息').click()
  const accepted = await receipt
  if (accepted.status() !== 202) throw new Error('Start failed: ' + accepted.status() + ' ' + await accepted.text())
  await expect(page.locator('.final-answer')).toContainText('先询问材料费上限', { timeout: 45000 })
  await expect(page.locator('.process-toggle')).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.final-answer .citation-pill')).toHaveCount(2)
  const record = await (await apiRequest.get('/api/sessions/' + session.id + '?round_limit=20')).json()
  const evidence = record.timeline.research
  assert.equal(evidence.runs[0].status, 'done')
  assert.equal(evidence.searches.filter(item => item.status === 'complete' || item.status === 'success').length, 2)
  assert.equal(evidence.sources.filter(item => item.kind === 'document').length, 1)
  assert.equal(evidence.sources.filter(item => item.kind === 'web').length, 2)
  assert.equal(queries.filter(item => !item.busy).length, 2)
  assert.equal(new Set(queries.map(item => item.term)).size, 2)
  assert.equal(queries.filter(item => item.channel === 'api.deepseek.com').length, forceFallback ? 2 : 0)
  assert.ok(queries.some(item => item.busy))
  assert.ok(queries.length <= 10)
  if (forceFallback) assert.equal(new Set(queries.filter(item => item.busy).map(item => item.channel)).size, 4)
  assert.ok(queries.every(item => !/蓝桉|4173|5000/.test(item.term)))
  assert.ok(noLeak.every(Boolean))
  for (const phase of ['plan', 'proposal', 'review', 'response', 'final']) {
    assert.equal(calls.filter(item => item.phase === phase).length, phase === 'final' ? 1 : 2, phase)
  }
  assert.ok(calls.filter(item => item.phase === 'proposal').every(item => item.hasMemory && item.hasDocument && item.hasWeb))
  const summary = calls.find(item => item.phase === 'final')
  assert.equal(summary.model, 'two')
  for (const [id, peer] of [['one', 'two'], ['two', 'one']]) {
    const call = phase => calls.find(item => item.model === id && item.phase === phase)
    assert.deepEqual(call('proposal').saw, [], 'The proposals must be independent')
    assert.ok(call('review').saw.includes(discussion[peer].proposal), 'Missing peer proposal for ' + id)
    assert.ok(call('response').saw.includes(discussion[peer].challenge), 'Missing targeted challenge for ' + id)
    assert.ok(summary.saw.includes(discussion[id].response), 'Missing response in synthesis from ' + id)
  }
  await page.reload()
  await expect(page.locator('.final-answer .citation-pill')).toHaveCount(2)
  await button('查看 2 项质疑与回应').click()
  await expect(page.locator('.thread')).toHaveCount(2)
  for (const [id, peer] of [['one', 'two'], ['two', 'one']]) {
    const thread = page.locator('.thread').filter({ hasText: discussion[id].proposal })
    await expect(thread).toContainText(discussion[peer].challenge)
    await expect(thread).toContainText(discussion[id].response)
  }
  if (process.argv.includes('--screenshot')) {
    const folder = path.join(root, 'logs/desktop-e2e')
    await fs.mkdir(folder, { recursive: true })
    await page.evaluate(() => document.fonts.ready)
    await page.locator('.messages-scroll').evaluate(el => { el.scrollTop = 0 })
    await page.screenshot({ path: path.join(folder, 'decision-result.png'), animations: 'disabled' })
  }
  assert.equal(calls.filter(item => item.phase !== 'memory').length, 9)
  assert.equal(calls.filter(item => item.phase === 'memory').length, 1)
  if (!forceFallback) assert.equal(queries.length, 3)
  assert.deepEqual(errors, [])
}
async function main() {
  await fs.access(api)
  await fs.access(path.join(frontend, 'index.html'))
  const temp = await fs.realpath(os.tmpdir())
  const folder = await fs.mkdtemp(path.join(temp, 'ai-group-decision-'))
  const token = crypto.randomBytes(32).toString('hex')
  const server = http.createServer(provider)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  let app, browser, apiRequest, search
  try {
    search = await searchFixture(folder, queries, forceFallback)
    app = await start(folder, token, search.env)
    apiRequest = await request.newContext({ baseURL: app.origin, failOnStatusCode: true,
      extraHTTPHeaders: { 'x-ai-group-desktop': token } })
    const session = await seed(apiRequest, 'http://127.0.0.1:' + server.address().port)
    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const page = await browser.newPage({ baseURL: app.origin, viewport: { width: 1366, height: 1080 } })
    page.setDefaultTimeout(15000)
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== app.origin) return route.abort()
      if (url.pathname.startsWith('/api/')) {
        const request = route.request()
        if (request.method() === 'GET') return route.continue({ headers: {
          ...request.headers(), 'x-ai-group-desktop': token,
        } })
        // Match the desktop bridge origin for writes.
        return apiRequest.fetch(url.href, { method: request.method(), data: request.postDataBuffer(),
          headers: { 'content-type': 'application/json', origin: 'app://ai-group' }, failOnStatusCode: false })
          .then(response => route.fulfill({ response }))
      }
      const file = path.resolve(frontend, '.' + decodeURIComponent(url.pathname === '/' ? '/index.html' : url.pathname))
      if (!file.startsWith(frontend + path.sep)) return route.abort()
      return route.fulfill({ path: file })
    })
    await check(page, session, apiRequest)
    assert.deepEqual(search.mistakes, [])
    console.log('PASS: decision workflow, two models, memory, document, citations and reload', queries.map(q => q.channel))
  } catch (error) {
    console.error('Model stages:', calls.map(item => item.phase), 'Search routes:', queries.map(item => item.channel))
    error.message = error.message.replaceAll(token, '[redacted]')
    throw error
  } finally {
    await browser?.close()
    await apiRequest?.dispose()
    server.closeAllConnections()
    server.close()
    await app?.stop()
    search?.close()
    const resolved = await fs.realpath(folder)
    assert.equal(path.dirname(resolved), temp)
    assert.ok(path.basename(resolved).startsWith('ai-group-decision-'))
    await fs.rm(resolved, { recursive: true })
  }
}
module.exports = { start, seed, check, provider, queries, calls, resources }
if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1 })
