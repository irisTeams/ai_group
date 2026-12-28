const { _electron: electron, expect } = require('../../../packages/workspace/node_modules/playwright/test')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { directoryUsage } = require('../src/storage.cjs')

async function main() {
  const root = path.resolve(__dirname, '..')
  const repository = path.resolve(root, '../..')
  const artifacts = path.join(repository, 'logs', 'about-settings')
  const installation = path.join(repository, 'dist/windows/win-unpacked')
  await fs.mkdir(artifacts, { recursive: true })
  await fs.mkdir(path.join(root, '.test-data'), { recursive: true })
  const profile = await fs.mkdtemp(path.join(root, '.test-data', 'about-'))
  const env = { ...process.env, AI_GROUP_DESKTOP_PROFILE: profile }
  delete env.ELECTRON_RUN_AS_NODE
  let application
  try {
    application = await electron.launch({ executablePath: path.join(installation, 'AI Group.exe'), env, timeout: 90000 })
    const page = await application.firstWindow()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.app-shell').waitFor({ timeout: 65000 })
    await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setBounds({ width: 1366, height: 900 }))
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name: '关于', exact: true }).click()
    await expect(page.locator('.about-storage')).toHaveAttribute('aria-busy', 'false', { timeout: 20000 })
    await expect(page.locator('.about-error')).toHaveCount(0)
    const about = await page.evaluate(() => window.aiGroupDesktop.getAbout())
    assert.equal(about.version, require('../package.json').version)
    assert.equal(about.packaged, true)
    assert.equal(about.installationPath, installation)
    assert.equal(about.dataPath, profile)
    const usage = await page.evaluate(() => window.aiGroupDesktop.getStorageUsage())
    // Native filesystem APIs count the ASAR archive once.
    assert.deepEqual(usage.installation, await directoryUsage(installation))
    assert.equal(usage.installation.status, 'complete')
    assert.ok(usage.installation.bytes > 0)
    assert.equal(usage.data.status, 'complete')
    assert.ok(usage.data.bytes >= (await fs.stat(path.join(profile, 'workspace', 'workspace.db'))).size)
    await fs.writeFile(path.join(profile, 'about-test.bin'), Buffer.alloc(2097152))
    const refreshed = await page.evaluate(() => window.aiGroupDesktop.getStorageUsage())
    assert.ok(refreshed.data.bytes >= usage.data.bytes + 2097152)
    await application.evaluate(({ shell }) => {
      globalThis.aboutOpenedFolders = []
      shell.openPath = async folder => { globalThis.aboutOpenedFolders.push(folder); return '' }
    })
    await page.getByRole('button', { name: '打开安装目录' }).click()
    await page.getByRole('button', { name: '打开应用数据目录' }).click()
    assert.deepEqual(await application.evaluate(() => globalThis.aboutOpenedFolders), [installation, profile])
    assert.equal(await page.evaluate(async () => {
      try { await window.aiGroupDesktop.openAboutFolder('unexpected-target'); return false } catch { return true }
    }), true)
    await page.getByRole('button', { name: '刷新占用空间' }).click()
    await expect(page.locator('.about-storage')).toHaveAttribute('aria-busy', 'false')
    for (const theme of ['light', 'dark']) {
      if (theme === 'dark') await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
      for (const width of [1366, 1024]) {
        await application.evaluate(({ BrowserWindow }, width) => BrowserWindow.getAllWindows()[0].setBounds({ width, height: 900 }), width)
        await page.evaluate(() => document.fonts.ready)
        await page.screenshot({ path: path.join(artifacts, `desktop-${theme}-${width}.png`), animations: 'disabled' })
        assert.equal(await page.locator('.about-settings').evaluate(el => el.scrollWidth <= el.clientWidth), true)
      }
    }
    assert.deepEqual(errors, [])
    console.log('PASS: packaged About version, paths, physical file sizes, refresh, fixed folder actions, and light/dark layouts')
  } finally {
    if (application) await application.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
