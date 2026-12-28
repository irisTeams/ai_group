// node quality/workflows/shared-window.cjs [<path-to-AI-Group.exe>]
// Default: dist/windows/win-unpacked/AI Group.exe.
// Redeem the one-time ticket in an isolated headless browser.
const assert = require('node:assert/strict')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const http = require('node:http')
const os = require('node:os')
const path = require('node:path')
const { desktopResources, playwright } = require('./locations.cjs')
const { _electron: electron, chromium, expect } = playwright
const { check, seed, provider, queries } = require('./decision-flow.cjs')
const { searchFixture } = require('./search-fixture.cjs')

async function run() {
  const temp = await fs.realpath(os.tmpdir())
  const folder = await fs.mkdtemp(path.join(temp, 'ai-group-shared-window-'))
  const server = http.createServer(provider)
  const profile = path.join(folder, 'profile')
  const executablePath = path.resolve(process.argv[2] || path.join(desktopResources, '..', 'AI Group.exe'))
  let search, desktop, browser
  try {
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    search = await searchFixture(folder, queries)
    const env = { ...process.env, ...search.env, AI_GROUP_DESKTOP_PROFILE: profile }
    delete env.ELECTRON_RUN_AS_NODE
    desktop = await electron.launch({ executablePath, env, timeout: 90000 })
    const client = await desktop.firstWindow()
    client.setDefaultTimeout(15000)
    await client.locator('.app-shell').waitFor({ timeout: 90000 })
    const intercepted = await desktop.evaluate(({ shell }) => {
      const stub = async url => { globalThis.handoffForTest = url }
      shell.openExternal = stub
      return shell.openExternal === stub
    })
    assert.ok(intercepted, 'The system browser must not be used in a test')
    const button = name => client.getByRole('button', { name, exact: true })
    await button('设置').click()
    await button('桌面应用').click()
    await button('在浏览器打开').click()
    await expect.poll(() => desktop.evaluate(() => !!globalThis.handoffForTest)).toBe(true)
    const url = await desktop.evaluate(() => globalThis.handoffForTest)
    assert.ok(/^http:\/\/127\.0\.0\.1:\d+\/_browser\/open\/[0-9a-f]{64}$/.test(url))
    const { origin } = new URL(url)
    browser = await chromium.launch({ channel: 'msedge', headless: true })
    const web = await browser.newPage({ baseURL: origin, viewport: { width: 1366, height: 960 } })
    await web.goto(url)
    await expect(web.locator('.app-shell')).toBeVisible()
    assert.equal(web.url(), origin + '/')
    assert.equal((await web.request.get(url)).status(), 410)
    const session = await seed(web.request, 'http://127.0.0.1:' + server.address().port)
    await button('返回会话').click()
    await client.reload()
    await expect(client.locator('[data-session-id="' + session.id + '"].active')).toBeVisible()
    const draft = client.getByRole('textbox', { name: '消息', exact: true })
    await draft.fill('保留当前桌面草稿')
    await client.evaluate(() => window.dispatchEvent(new Event('blur')))
    await check(web, session, web.request)
    await client.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(client.locator('.final-answer')).toContainText('先询问材料费上限')
    await expect(draft).toHaveValue('保留当前桌面草稿')
    // Exercise the real app protocol, including headers in both directions.
    const initialTag = await client.evaluate(async () => {
      const response = await fetch('/api/research/settings')
      return response.headers.get('ETag')
    })
    assert.ok(initialTag, 'The desktop bridge must forward the revision')
    const changed = await web.request.put('/api/research/settings', {
      headers: { 'If-Match': initialTag },
      data: { deepseek_enabled: false, api_key: 'new-key-in-second-window' },
    })
    assert.equal(changed.status(), 200)
    assert.notEqual(changed.headers().etag, initialTag)
    const result = await client.evaluate(async tag => {
      const reply = await fetch('/api/research/settings', {
        method: 'PUT', headers: { 'Content-Type': 'application/json', 'If-Match': tag },
        body: JSON.stringify({ deepseek_enabled: false, clear_api_key: true }),
      })
      return reply.status
    }, initialTag)
    assert.equal(result, 412, 'An old desktop form cannot erase the newer browser setting')
    assert.equal((await (await web.request.get('/api/research/settings')).json()).has_api_key, true)
    assert.deepEqual(search.mistakes, [])
    console.log('PASS: Electron handoff, one-time ticket, real browser SSE, reply synchronization, draft preservation and stale search protection')
  } finally {
    await browser?.close()
    await desktop?.close()
    search?.close()
    server.closeAllConnections()
    server.close()
    const resolved = await fs.realpath(folder)
    assert.equal(path.dirname(resolved), temp)
    assert.ok(path.basename(resolved).startsWith('ai-group-shared-window-'))
    await fs.rm(resolved, { recursive: true })
  }
}
run().catch(error => {
  console.error(error.message.replaceAll(/\/_browser\/open\/[a-z0-9]+/gi, '/_browser/open/[redacted]'))
  process.exitCode = 1
})
