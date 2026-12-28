// node quality/workflows/web-workspace.cjs [--dev | <web-exe>] [--deepseek]
// node quality/workflows/web-workspace.cjs --shared [--dev | <desktop-resources>] [--deepseek]
// Defaults to dist/windows. Model and search requests use local fixtures.
const assert = require('node:assert/strict')
const { execFile, spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const readline = require('node:readline')
const { parseArgs, promisify } = require('node:util')
const { desktopResources, webExecutable, python, desktopService, webService, playwright } = require('./locations.cjs')
const { chromium, request } = playwright
const { check, seed, provider, queries, calls } = require('./decision-flow.cjs')
const { searchFixture } = require('./search-fixture.cjs')

const { values: { dev, shared, deepseek }, positionals } = parseArgs({
  allowPositionals: true,
  options: { dev: { type: 'boolean' }, shared: { type: 'boolean' }, deepseek: { type: 'boolean' } },
})

async function start(folder, token, searchEnv) {
  assert.ok(positionals.length <= (dev ? 0 : 1), 'Use --dev, a standalone exe or a desktop resources folder with --shared')
  const target = positionals[0] || (shared ? desktopResources : webExecutable)
  const executable = dev ? python : path.resolve(target, shared ? 'backend/ai-group-api.exe' : '')
  const prefix = dev ? [shared ? desktopService : webService] : []
  await fs.access(executable)
  const workspace = path.join(folder, 'workspace')
  const args = shared ? [] : ['--no-browser', '--port', '0', '--data-dir', workspace]
  // Do not inherit user model settings, proxy credentials or workspace locations.
  const env = {
    PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, WINDIR: process.env.WINDIR,
    TEMP: folder, TMP: folder, APPDATA: folder, LOCALAPPDATA: folder, USERPROFILE: folder, HOME: folder,
    PYTHONUTF8: '1', PYTHONUNBUFFERED: '1', PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1',
    AI_GROUP_DESKTOP_DATA: workspace, ...searchEnv, HTTP_PROXY: searchEnv.HTTPS_PROXY,
  }
  if (shared) env.AI_GROUP_DESKTOP_TOKEN = token
  const options = { cwd: folder, env, windowsHide: true }
  const child = spawn(executable, [...prefix, ...args], { ...options, stdio: ['pipe', 'pipe', 'ignore'] })
  const closed = once(child, 'close')
  const deadline = setTimeout(() => child.kill(), 90000)
  const marker = shared ? 'AI_GROUP_READY ' : 'AI_GROUP_WEB_READY '
  try {
    for await (const line of readline.createInterface({ input: child.stdout })) {
      if (!line.startsWith(marker)) continue
      const { port } = JSON.parse(line.slice(marker.length))
      assert.ok(Number.isInteger(port) && port > 0 && port < 65536)
      return {
        origin: 'http://127.0.0.1:' + port,
        async stop() {
          const timer = setTimeout(() => child.kill(), 45000)
          try {
            if (shared) child.stdin.end()
            else await promisify(execFile)(executable, [...prefix, '--stop', '--data-dir', workspace],
              { ...options, timeout: 40000 })
            assert.equal((await closed)[0], 0, 'Workspace did not exit cleanly')
          } finally {
            clearTimeout(timer)
            if (child.exitCode === null) child.kill()
            await closed
          }
        },
      }
    }
    throw new Error('Workspace did not start, exit code ' + (await closed)[0])
  } catch (error) {
    child.kill()
    await closed
    throw error
  } finally {
    clearTimeout(deadline)
  }
}

async function openWorkspace(page, origin, api, session) {
  let entry = '/'
  if (shared) {
    assert.equal((await page.request.get('/')).status(), 401)
    const { ticket } = await (await api.post('/_browser/launch')).json()
    assert.ok(typeof ticket === 'string' && /^[a-f0-9]{64}$/.test(ticket), 'Missing browser handoff')
    entry = '/_browser/open/' + ticket
  }
  let streamed = false
  let privateHeader = false
  page.on('request', req => {
    if (req.headers()['x-ai-group-desktop']) privateHeader = true
  })
  page.on('response', res => {
    if (res.ok() && res.url().startsWith(origin + '/api/discussion/stream/') &&
        res.headers()['content-type']?.startsWith('text/event-stream')) streamed = true
  })
  await check(page, session, api, entry)
  assert.ok(page.url() === origin + '/', 'The browser did not settle on the workspace root')
  assert.ok(streamed, 'No live server-sent events received')
  assert.ok(!privateHeader, 'The web UI must use its own browser session')
  assert.ok((await page.context().cookies(origin)).some(cookie => cookie.httpOnly && cookie.sameSite === 'Strict'))
  if (shared) assert.equal((await page.request.get(entry, { maxRedirects: 0 })).status(), 410)

  // Both clients should see the same completed run.
  const readRun = async client => {
    const result = await client.get('/api/sessions/' + session.id + '?round_limit=20')
    assert.equal(result.status(), 200)
    const record = await result.json()
    assert.equal(record.id, session.id)
    const run = record.timeline.research.runs[0]
    assert.ok(run.id && run.status === 'done')
    return run.id
  }
  assert.equal(await readRun(page.request), await readRun(api))
}

async function main() {
  const temp = await fs.realpath(os.tmpdir())
  const folder = await fs.mkdtemp(path.join(temp, 'ai-group-web-e2e-'))
  const token = shared ? randomBytes(32).toString('hex') : undefined
  const server = http.createServer(provider)
  let search, app, api, browser
  try {
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    search = await searchFixture(folder, queries, deepseek)
    app = await start(folder, token, search.env)
    api = await request.newContext({ baseURL: app.origin, failOnStatusCode: true,
      extraHTTPHeaders: shared ? { 'x-ai-group-desktop': token } : { origin: app.origin } })
    if (!shared) {
      await api.get('/')
      assert.ok((await api.storageState()).cookies.some(cookie => cookie.httpOnly))
    }
    const session = await seed(api, 'http://127.0.0.1:' + server.address().port)
    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const page = await browser.newPage({ baseURL: app.origin, viewport: { width: 1366, height: 1080 } })
    page.setDefaultTimeout(15000)
    await openWorkspace(page, app.origin, api, session)
    assert.deepEqual(search.mistakes, [])
  } finally {
    try {
      await Promise.all([browser?.close(), api?.dispose()])
    } finally {
      try { await app?.stop() }
      finally {
        server.closeAllConnections()
        server.close()
        search?.close()
        const resolved = await fs.realpath(folder)
        assert.equal(path.dirname(resolved), temp)
        assert.ok(path.basename(resolved).startsWith('ai-group-web-e2e-'))
        await fs.rm(resolved, { recursive: true, maxRetries: 4 })
      }
    }
  }
  console.log('PASS', shared ? 'desktop handoff' : 'standalone web', 'Edge, shared run, live stream, decision, citations and reload')
}

main().catch(error => {
  // Strip tickets and credentials from failure reports.
  const message = error.message.replace(/\/_browser\/open\/\S+/g, '/_browser/open/[redacted]')
    .replace(/[a-f\d]{32,}|fixture-only/gi, '[redacted]')
  console.error(message, 'Model stages:', calls.map(item => item.phase), 'Search routes:', queries.map(item => item.channel))
  process.exitCode = 1
})
