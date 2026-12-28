// Check startup and recovery with an isolated desktop profile.
const { _electron: electron, expect } = require('../../../packages/workspace/node_modules/playwright/test')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const root = path.resolve(__dirname, '..')
const repository = path.resolve(root, '../..')
const artifacts = path.join(repository, 'logs/desktop-e2e')
const executablePath = path.resolve(process.argv[2] || path.join(repository, 'dist/windows/win-unpacked/AI Group.exe'))

async function checkSplash(page, theme) {
  const splash = page.locator('#startup')
  await expect(splash.locator('.startup-ring')).toBeVisible()
  await expect(splash).toHaveCSS('background-color', theme === 'dark' ? 'rgb(25, 26, 29)' : 'rgb(255, 255, 255)')
  await expect(splash.locator('.startup-controls button')).toHaveCount(3)
  await expect(splash.locator('img')).toHaveJSProperty('complete', true)
  assert.equal((await splash.innerText()).trim(), '')
  const offset = await splash.locator('.startup-mark').evaluate(mark => {
    const box = mark.getBoundingClientRect()
    return [box.left + box.width / 2 - innerWidth / 2, box.top + box.height / 2 - innerHeight / 2,
      mark.querySelector('img').naturalWidth]
  })
  assert.ok(Math.abs(offset[0]) < 1 && Math.abs(offset[1]) < 1 && offset[2] > 0)
  await page.screenshot({ path: path.join(artifacts, 'startup-' + theme + '.png'), animations: 'disabled' })
}

async function checkHandoff(page, theme) {
  await page.waitForURL('app://ai-group/', { timeout: 70000 })
  await expect(page.locator('#app .app-shell')).toBeVisible({ timeout: 15000 })
  await expect(page.locator('#startup')).toHaveCount(0)
  await expect(page.locator('#app')).toHaveJSProperty('inert', false)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.getByRole('button', { name: '关闭窗口', exact: true })).toHaveCount(1)
}

async function main() {
  await fs.mkdir(artifacts, { recursive: true })
  await fs.mkdir(path.join(root, '.test-data'), { recursive: true })
  const profile = await fs.mkdtemp(path.join(root, '.test-data/startup-'))
  const env = { ...process.env, AI_GROUP_DESKTOP_PROFILE: profile }
  delete env.ELECTRON_RUN_AS_NODE
  const app = await electron.launch({ executablePath, args: [], env, timeout: 90000 })
  try {
    const page = await app.firstWindow()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await checkSplash(page, 'light')
    await checkHandoff(page, 'light')
    await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    const retry = page.getByRole('button', { name: '重新连接', exact: true })
    // Inject only the notification to keep the test connection alive.
    const servicePid = await app.evaluate(({ app, BrowserWindow }, profile) => {
      if (app.getPath('userData') !== profile) throw new Error('Expected an isolated desktop profile')
      const child = process._getActiveHandles().find(handle => handle.constructor.name === 'ChildProcess'
        && handle.spawnargs.some(arg => /ai-group-api\.exe$/i.test(arg)))
      BrowserWindow.getAllWindows()[0].webContents.emit('render-process-gone', {}, { reason: 'crashed' })
      return child.pid
    }, profile)
    await expect(retry).toBeVisible({ timeout: 15000 })
    await retry.click()
    await checkHandoff(page, 'dark')
    assert.equal(await app.evaluate((_, pid) => process._getActiveHandles().some(handle =>
      handle.constructor.name === 'ChildProcess' && handle.pid === pid && handle.exitCode === null), servicePid), true)
    await app.evaluate(({ app }, expectedProfile) => {
      if (app.getPath('userData') !== expectedProfile) throw new Error('Expected an isolated desktop profile')
      const child = process._getActiveHandles().find(handle => handle.constructor.name === 'ChildProcess'
        && handle.spawnargs.some(arg => /ai-group-api\.exe$/i.test(arg)))
      if (!child) throw new Error('No bundled test service')
      child.kill()
    }, profile)
    await expect(retry).toBeVisible({ timeout: 15000 })
    await expect(retry).toBeFocused()
    await expect(page.locator('.startup-mark')).toBeHidden()
    await expect(page.locator('#detail')).toContainText('已保存的数据')
    await expect(page.locator('#detail')).not.toContainText(profile)
    await page.screenshot({ path: path.join(artifacts, 'startup-recovery.png'), animations: 'disabled' })
    await page.getByRole('button', { name: '最大化窗口' }).click()
    await page.getByRole('button', { name: '还原窗口' }).click()
    await page.emulateMedia({ reducedMotion: 'reduce' })
    const navigations = []
    page.on('framenavigated', frame => { if (frame === page.mainFrame()) navigations.push(frame.url()) })
    await retry.press('Enter')
    await checkSplash(page, 'dark')
    await expect(page.locator('.startup-ring')).toHaveCSS('animation-name', 'none')
    await checkHandoff(page, 'dark')
    assert.deepEqual(navigations, ['app://ai-group/'], 'Retry must update in place until workspace handoff')
    assert.deepEqual(errors, [])
    console.log('PASS: clean light/dark startup, keyboard recovery, native controls and single workspace navigation')
  } finally { await app.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
