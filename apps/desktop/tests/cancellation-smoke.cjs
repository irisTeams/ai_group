const { _electron: electron, expect } = require('../../../packages/workspace/node_modules/playwright/test')
const fs = require('node:fs/promises')
const path = require('node:path')
const http = require('node:http')
const assert = require('node:assert/strict')

async function main() {
  const root = path.resolve(__dirname, '..')
  const repository = path.resolve(root, '../..')
  const artifacts = path.join(repository, 'logs/desktop-cancellation')
  await fs.mkdir(artifacts, { recursive: true })
  await fs.mkdir(path.join(root, '.test-data'), { recursive: true })
  const profile = await fs.mkdtemp(path.join(root, '.test-data/cancellation-'))
  const calls = []
  const server = http.createServer(async (request, response) => {
    let body = ''
    for await (const chunk of request) body += chunk
    const input = JSON.parse(body)
    const record = { stream: !!input.stream, closed: false }
    calls.push(record)
    response.on('close', () => { record.closed = true })
    response.writeHead(200, { 'Content-Type': input.stream ? 'text/event-stream' : 'application/json' })
    response.write(input.stream ? 'data: ' + JSON.stringify({ id: 'silent-fixture', object: 'chat.completion.chunk',
      created: 0, model: 'fixture', choices: [{ index: 0, delta: { role: 'assistant', content: '已保留的部分分析。' }, finish_reason: null }] }) + '\n\n' : '{')
    // Deliberately no heartbeat and no completion, including the title request.
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const env = { ...process.env, AI_GROUP_DESKTOP_PROFILE: profile, NO_PROXY: '127.0.0.1,localhost' }
  delete env.ELECTRON_RUN_AS_NODE
  let app
  try {
    app = await electron.launch({ executablePath: path.join(repository, 'dist/windows/win-unpacked/AI Group.exe'), env, timeout: 90000 })
    const page = await app.firstWindow()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.app-shell').waitFor({ timeout: 65000 })
    await page.evaluate(async endpoint => {
      async function send(url, body, method = 'POST') {
        const response = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        if (!response.ok) throw new Error(`Fixture setup failed: ${response.status}`)
        return response.json()
      }
      const provider = await send('/api/models/providers', { name: 'Ollama', api_base: endpoint })
      for (let index = 0; index < 2; index++) {
        await send('/api/models/configs', { name: `停止测试 ${index}`, model_name: 'fixture', api_base: endpoint,
          provider_id: provider.id, api_key: '', enabled: true, context_window: 16384 })
      }
      await send('/api/memory/settings', { enabled: false, suggest_after_run: false, recall_history: false }, 'PUT')
    }, `http://127.0.0.1:${server.address().port}/v1`)
    await page.reload()
    await page.locator('.app-shell').waitFor()
    await page.keyboard.press('Control+n')
    await page.getByLabel('消息', { exact: true }).fill('本地测试：比较两种技术路线。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await expect.poll(() => calls.length, { timeout: 15000 }).toBe(3)
    assert.equal(calls.filter(call => !call.stream).length, 1)
    await expect(page.getByText('已保留的部分分析。', { exact: true }).first()).toBeVisible()
    await page.getByRole('button', { name: '停止生成', exact: true }).click()
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 5000 })
    await expect.poll(() => calls.every(call => call.closed), { timeout: 2000 }).toBe(true)
    await expect(page.locator('.run-notice')).toContainText('已停止')
    await page.screenshot({ path: path.join(artifacts, 'stopped-light.png') })
    await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
    await page.reload()
    await expect(page.locator('.run-notice')).toContainText('已停止')
    await expect(page.getByText('已保留的部分分析。', { exact: true }).first()).toBeVisible()
    await page.screenshot({ path: path.join(artifacts, 'stopped-dark.png') })
    const saved = await page.evaluate(async () => (await (await fetch('/api/sessions/')).json()).items[0])
    assert.equal(saved.title_status, 'cancelled')
    assert.equal(saved.title, '新讨论')
    assert.equal(calls.length, 3)
    assert.deepEqual(errors, [])
    console.log('PASS: desktop stop closes both silent model requests and title, preserves partials across reload, no new calls')
  } finally {
    if (app) await app.close()
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
