const { _electron: electron, expect } = require('../../../packages/workspace/node_modules/playwright/test')
const fs = require('node:fs/promises')
const path = require('node:path')
const http = require('node:http')
const assert = require('node:assert/strict')

async function main() {
  const root = path.resolve(__dirname, '..')
  const repository = path.resolve(root, '../..')
  const development = process.argv.includes('--dev')
  const artifacts = path.join(repository, 'logs', development ? 'desktop-dev-e2e' : 'desktop-e2e')
  await fs.mkdir(artifacts, { recursive: true })
  await fs.mkdir(path.join(root, '.test-data'), { recursive: true })
  const profile = process.argv[3] || await fs.mkdtemp(path.join(root, '.test-data', 'electron-'))
  await fs.mkdir(profile, { recursive: true })
  const server = http.createServer(async (request, response) => {
    let body = ''
    for await (const chunk of request) body += chunk
    const input = JSON.parse(body || '{}')
    if (input.stream) {
      response.writeHead(200, { 'Content-Type': 'text/event-stream' })
      await new Promise(resolve => setTimeout(resolve, 1800))
      response.write('data: ' + JSON.stringify({ id: 'local-test', object: 'chat.completion.chunk', created: 0, model: 'desktop-test', choices: [{ index: 0, delta: { role: 'assistant', content: '桌面版测试回复：会话可以正常保存。' }, finish_reason: null }] }) + '\n\n')
      response.end('data: ' + JSON.stringify({ id: 'local-test', object: 'chat.completion.chunk', created: 0, model: 'desktop-test', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    } else {
      response.writeHead(200, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify({ id: 'local-test-title', object: 'chat.completion', created: 0, model: 'desktop-test', choices: [{ index: 0, message: { role: 'assistant', content: '桌面功能验证' }, finish_reason: 'stop' }], usage: { prompt_tokens: 10, completion_tokens: 6, total_tokens: 16 } }))
    }
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  const executablePath = development ? require('electron') : process.argv[2] || path.join(repository, 'dist/windows/win-unpacked/AI Group.exe')
  const env = { ...process.env, AI_GROUP_DESKTOP_PROFILE: profile, NO_PROXY: '127.0.0.1,localhost' }
  delete env.ELECTRON_RUN_AS_NODE
  let app
  try {
    app = await electron.launch({ executablePath, args: development ? [root] : [], env, timeout: 90000 })
    const page = await app.firstWindow()
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.locator('.app-shell').waitFor({ timeout: 65000 })
    await page.screenshot({ path: path.join(artifacts, 'desktop-first-launch.png') })
    const preferences = await app.evaluate(({ BrowserWindow }) => {
      const win = BrowserWindow.getAllWindows()[0]
      const prefs = win.webContents.getLastWebPreferences()
      return { sandbox: prefs.sandbox, nodeIntegration: prefs.nodeIntegration, contextIsolation: prefs.contextIsolation }
    })
    assert.deepEqual(preferences, { sandbox: true, nodeIntegration: false, contextIsolation: true })
    assert.equal(await page.evaluate(() => typeof window.require), 'undefined')
    await page.evaluate(async apiBase => {
      async function post(url, body) {
        const response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        if (!response.ok) throw new Error('Fixture setup: ' + response.status + ' ' + await response.text())
        return response.json()
      }
      const provider = await post('/api/models/providers', { name: 'Ollama', api_base: apiBase })
      const model = await post('/api/models/configs', { name: '本地测试模型', model_name: 'desktop-test', api_base: apiBase, api_key: '', provider_id: provider.id, enabled: true })
      // Review and synthesis require two participants.
      await post('/api/models/configs', { name: '本地审阅模型', model_name: 'desktop-review', api_base: apiBase, api_key: '', provider_id: provider.id, enabled: true })
      await post('/api/models/chief-judge', { model_id: model.id })
    }, `http://127.0.0.1:${port}/v1`)
    await page.reload()
    await page.locator('.app-shell').waitFor()
    await expect(page.locator('input[type=file]')).toHaveAttribute('accept', /\.pdf/)
    await expect(page.locator('input[type=file]')).not.toHaveAttribute('accept', /\.png/)
    await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    assert.equal((await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].getBackgroundColor())).toLowerCase(), '#191a1d')
    await page.getByRole('button', { name: '最大化窗口', exact: true }).click()
    await expect(page.getByRole('button', { name: '还原窗口', exact: true })).toBeVisible()
    await page.getByRole('button', { name: '还原窗口', exact: true }).click()
    await page.getByRole('button', { name: '最小化窗口', exact: true }).click()
    assert.equal(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isMinimized()), true)
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].restore())
    const selectSettings = async label => {
      const select = page.getByRole('combobox', { name: '设置分类', exact: true })
      if (await select.isVisible()) {
        await select.click()
        await page.getByRole('option', { name: label, exact: true }).click()
      } else await page.locator('.settings-nav').getByRole('button', { name: label, exact: true }).click()
    }
    for (const width of [1440, 1024]) {
      await app.evaluate(({ BrowserWindow }, width) => BrowserWindow.getAllWindows()[0].setBounds({ width, height: 900 }), width)
      if (!(await page.locator('.settings-workspace').isVisible())) await page.getByRole('button', { name: '设置', exact: true }).click()
      await expect(page.locator('.sidebar')).toBeHidden()
      await expect(page.getByRole('button', { name: '返回会话', exact: true })).toBeVisible()
      await selectSettings('联网搜索')
      await expect(page.getByRole('heading', { name: '联网搜索', exact: true })).toBeVisible()
      await expect(page.getByRole('switch', { name: 'DeepSeek 备用搜索' })).toBeEnabled()
      await expect(page.locator('.settings-detail input')).toHaveCount(1)
      await expect(page.locator('.settings-detail')).not.toContainText(/轮询|自有渠道|添加渠道/)
      const scroll = await page.locator('.settings-detail').evaluate(el => {
        el.scrollTop = 300
        return { top: el.scrollTop, scrollbar: getComputedStyle(el).scrollbarWidth, overflow: el.scrollWidth - el.clientWidth }
      })
      assert.equal(scroll.top, 0, 'The compact search settings should fit without scrolling')
      assert.equal(scroll.scrollbar, 'none')
      assert.equal(scroll.overflow, 0)
      await page.locator('.settings-detail').evaluate(el => { el.scrollTop = 0 })
      await page.screenshot({ path: path.join(artifacts, `desktop-settings-${width}.png`) })
    }
    await selectSettings('讨论预算')
    await expect(page.getByRole('button', { name: /不限整轮预算/ })).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('button', { name: /自定义预算/ }).click()
    // Zoom in to exercise scrolling on a long form.
    const zoom = factor => app.evaluate(({ BrowserWindow }, value) => BrowserWindow.getAllWindows()[0].webContents.setZoomFactor(value), factor)
    await zoom(2)
    try {
      await expect.poll(() => page.locator('.settings-detail').evaluate(el => {
        el.scrollTop = 300
        return el.scrollTop
      })).toBeGreaterThan(0)
    } finally {
      await zoom(1)
    }
    await page.getByRole('spinbutton', { name: /^每轮模型调用上限/ }).fill('24')
    await page.getByRole('button', { name: '保存预算', exact: true }).click()
    await expect(page.getByText('预算已保存，从下一轮开始生效。', { exact: true })).toBeVisible()
    await page.keyboard.press('Control+b')
    await expect(page.locator('.sidebar')).toBeHidden()
    await expect(page.locator('.sidebar')).not.toHaveClass(/collapsed/)
    await page.getByRole('button', { name: '返回会话', exact: true }).click()
    await expect(page.locator('.sidebar')).toBeVisible()
    await page.keyboard.press('Control+b')
    await expect(page.locator('.sidebar')).toHaveClass(/collapsed/)
    await page.keyboard.press('Control+b')
    await page.keyboard.press('Control+n')
    await expect(page.locator('.session-item.active')).toHaveCount(1)
    await expect(page.locator('.new-session-button')).toBeEnabled()
    await page.locator('input[type=file]').setInputFiles({ name: 'desktop-note.txt', mimeType: 'text/plain', buffer: Buffer.from('Desktop attachment constraint: 4173.') })
    await expect(page.getByRole('button', { name: '预览 desktop-note.txt' })).toBeEnabled()
    await page.getByRole('button', { name: '预览 desktop-note.txt' }).click()
    const downloadPath = path.join(profile, 'downloaded-note.txt')
    await app.evaluate(({ session }, downloadPath) => {
      session.defaultSession.once('will-download', (_event, item) => item.setSavePath(downloadPath))
    }, downloadPath)
    await page.getByRole('button', { name: '下载附件', exact: true }).click()
    await expect.poll(() => fs.readFile(downloadPath, 'utf8').catch(() => '')).toContain('4173')
    await page.keyboard.press('Escape')
    await page.getByLabel('消息', { exact: true }).fill('验证桌面版的消息保存。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeVisible()
    await page.getByRole('button', { name: '关闭窗口', exact: true }).click()
    const confirmation = page.getByRole('dialog', { name: '结束讨论并退出？' })
    await expect(confirmation).toBeVisible()
    await confirmation.getByRole('button', { name: '取消', exact: true }).click()
    await expect(page.getByText('桌面版测试回复：会话可以正常保存。', { exact: true }).first()).toBeVisible({ timeout: 25000 })
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 25000 })
    const usage = page.locator('.run-usage').last()
    await expect(usage).toBeVisible()
    await usage.locator('summary').click()
    await expect(usage.getByText('服务商已报告 Token', { exact: true })).toBeVisible()
    await expect(usage.locator('tbody')).toContainText('独立分析')
    await expect(usage.locator('tbody')).toContainText('汇总')
    await expect(usage.locator('tbody')).toContainText('未返回')
    await expect(page.getByText('附件格式与限制')).toHaveCount(0)
    await page.getByRole('button', { name: '修改会话标题', exact: true }).click()
    await page.locator('.workspace-header').getByLabel('会话名称').fill('桌面会话手动标题')
    await page.getByRole('button', { name: '保存会话标题', exact: true }).click()
    await expect(page.locator('.breadcrumb-current')).toHaveText('桌面会话手动标题')
    await expect(page.locator('.session-item.active .session-title')).toHaveText('桌面会话手动标题')
    await page.getByRole('button', { name: '编辑消息', exact: true }).scrollIntoViewIfNeeded()
    await page.locator('.user-message').last().hover()
    await page.getByRole('button', { name: '编辑消息', exact: true }).click()
    const editor = page.getByRole('textbox', { name: '编辑消息内容', exact: true })
    await expect(editor).toHaveValue('验证桌面版的消息保存。')
    await editor.fill('验证桌面编辑后重新发送，继续保留附件。')
    await page.screenshot({ path: path.join(artifacts, 'desktop-message-editor.png') })
    await page.getByRole('button', { name: '重新发送', exact: true }).click()
    await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: '编辑消息', exact: true })).toBeDisabled()
    await app.evaluate(({ app }) => app.quit())
    await expect(confirmation).toBeVisible()
    await confirmation.getByRole('button', { name: '取消', exact: true }).click()
    await expect(page.getByRole('button', { name: '编辑消息', exact: true })).toBeEnabled({ timeout: 30000 })
    await expect(page.locator('.user-bubble')).toHaveCount(1)
    await expect(page.locator('.user-bubble')).toHaveText('验证桌面编辑后重新发送，继续保留附件。')
    await page.screenshot({ path: path.join(artifacts, 'desktop-chat.png') })
    await page.reload()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await expect(page.locator('.sent-attachments')).toContainText('desktop-note.txt')
    await expect(page.getByText('桌面版测试回复：会话可以正常保存。', { exact: true }).first()).toBeVisible({ timeout: 15000 })
    assert.deepEqual(errors, [])
    await app.close()
    app = undefined
    assert.ok((await fs.stat(path.join(profile, 'workspace', 'workspace.db'))).size > 0)
    app = await electron.launch({ executablePath, args: development ? [root] : [], env, timeout: 90000 })
    const reopened = await app.firstWindow()
    await expect(reopened.getByText('桌面版测试回复：会话可以正常保存。', { exact: true }).first()).toBeVisible({ timeout: 65000 })
    await expect(reopened.locator('html')).toHaveAttribute('data-theme', 'dark')
    await expect(reopened.locator('.sent-attachments')).toContainText('desktop-note.txt')
    await expect(reopened.locator('.run-usage').last()).toBeVisible()
    await expect(reopened.locator('.breadcrumb-current')).toHaveText('桌面会话手动标题')
    await expect(reopened.locator('.user-bubble')).toHaveCount(1)
    await expect(reopened.locator('.user-bubble')).toHaveText('验证桌面编辑后重新发送，继续保留附件。')
    await app.evaluate(() => {
      const child = process._getActiveHandles().find(handle => handle.constructor.name === 'ChildProcess' && handle.spawnargs.some(arg => /(?:ai-group-api\.exe|[\\/]desktop[\\/]service\.py)$/.test(arg)))
      if (!child) throw new Error('No bundled backend process')
      child.kill()
    })
    await expect(reopened.getByRole('button', { name: '重新连接', exact: true })).toBeVisible()
    await expect(reopened.locator('html')).toHaveAttribute('data-theme', 'dark')
    await reopened.screenshot({ path: path.join(artifacts, 'desktop-recovery.png') })
    await reopened.getByRole('button', { name: '重新连接', exact: true }).click()
    await expect(reopened.getByText('桌面版测试回复：会话可以正常保存。', { exact: true }).first()).toBeVisible({ timeout: 65000 })
    await app.close()
    app = undefined
    console.log('PASS: packaged Electron, first run, SQLite persistence, model streaming, window controls, close confirmation, hidden scrollbars, keyboard navigation and crash recovery')
  } catch (error) {
    if (app) {
      const windows = app.windows()
      if (windows[0]) {
        console.error((await windows[0].locator('body').innerText()).slice(0, 3000))
        await windows[0].screenshot({ path: path.join(artifacts, 'failure.png') }).catch(() => {})
      }
    }
    throw error
  } finally {
    if (app) await app.close().catch(() => {})
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
