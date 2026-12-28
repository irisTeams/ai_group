import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath, repositoryRoot } from '../playwright.paths'
import { openSettings } from './helpers/settings'

const artifacts = logPath('about-settings')
const release = JSON.parse(await fs.readFile(path.join(repositoryRoot, 'apps/desktop/package.json'), 'utf8'))

test.beforeEach(async ({ page }) => {
  await fs.mkdir(artifacts, { recursive: true })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: 'http://127.0.0.1:18003' + url.pathname + url.search })
  })
})

test('About shows the release version, explains web storage, and adapts to both themes and small screens', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'storage', { configurable: true, value: { estimate: async () => ({ usage: 2097152, quota: 1073741824 }) } })
  })
  await page.goto('/')
  await openSettings(page, '关于')
  await expect(page.getByRole('button', { name: '桌面应用', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '在浏览器打开', exact: true })).toHaveCount(0)
  await expect(page.locator('.about-version')).toHaveText(`v${release.version}`)
  await expect(page.locator('.about-sizes')).toContainText('约 2 MB')
  await expect(page.locator('.about-details')).toContainText('访问地址')
  await expect(page.locator('.about-details')).not.toContainText('安装位置')
  await expect(page.getByText('仅统计当前站点，不含工作区数据')).toBeVisible()
  for (const theme of ['light', 'dark']) {
    if (theme === 'dark') await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
    for (const width of [1366, 1024, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
      await page.evaluate(() => document.fonts.ready)
      await expect(page.getByRole('heading', { name: '关于', exact: true })).toBeVisible()
      await page.screenshot({ path: path.join(artifacts, `web-${theme}-${width}.png`), animations: 'disabled' })
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect(await page.locator('.about-settings').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
    }
  }
  await page.reload()
  await expect(page.locator('.about-version')).toHaveText(`v${release.version}`)
  await page.getByRole('button', { name: '返回会话', exact: true }).click()
  await expect(page.getByLabel('消息', { exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('desktop browser access waits for the bridge and recovers without displaying launch details', async ({ page }) => {
  const requests: string[] = []
  page.on('request', req => {
    if (new URL(req.url()).pathname.startsWith('/_browser/')) requests.push(req.method())
  })
  await page.addInitScript(() => {
    let attempt = 0
    window.aiGroupDesktop = {
      platform: 'win32',
      getState: async () => ({ version: '0.4.0', maximized: false, focused: true, status: 'ready', error: '' }),
      onState: () => () => {}, onCloseRequested: () => () => {},
      minimize: async () => {}, maximize: async () => window.aiGroupDesktop!.getState(), close: async () => {}, retry: async () => {}, openDataFolder: async () => '',
      openInBrowser: async () => {
        attempt++
        if (attempt === 1) return new Promise<boolean>(resolve => {
          window.addEventListener('finish-launch', () => resolve(false), { once: true })
        })
        if (attempt === 2) throw new Error('PRIVATE_LAUNCH_DETAIL')
        return true
      },
    }
  })
  await page.goto('/')
  await openSettings(page, '桌面应用')
  const launch = page.getByRole('button', { name: '在浏览器打开', exact: true })
  const hint = page.locator('.browser-access [role="alert"]')
  await expect(launch).toHaveAccessibleDescription('关闭桌面应用后会断开连接')
  await launch.click()
  await expect(launch).toBeDisabled()
  await page.evaluate(() => window.dispatchEvent(new Event('finish-launch')))
  await expect(hint).toHaveText('未能打开浏览器，请重试')
  await launch.click()
  await expect(hint).toHaveText('未能打开浏览器，请重试')
  await expect(page.locator('body')).not.toContainText('PRIVATE_LAUNCH_DETAIL')
  await launch.click()
  await expect(launch).toBeEnabled()
  await expect(hint).toHaveCount(0)
  await expect(launch).toHaveAccessibleDescription('关闭桌面应用后会断开连接')
  expect(requests).toEqual([])
})

test('desktop About preserves version and locations when scanning fails, then supports retry and partial results', async ({ page }) => {
  await page.addInitScript(() => {
    let attempt = 0
    window.aiGroupDesktop = {
      platform: 'win32',
      getState: async () => ({ version: '0.9.8', maximized: false, focused: true, status: 'ready', error: '' }),
      onState: () => () => {}, onCloseRequested: () => () => {},
      minimize: async () => {}, maximize: async () => window.aiGroupDesktop!.getState(), close: async () => {}, retry: async () => {}, openDataFolder: async () => '',
      getAbout: async () => ({ version: '0.9.8', packaged: true, platform: 'win32', arch: 'x64', electron: '44.7.0', chromium: '152.0.0.0',
        installationPath: 'C:\\Applications\\很长的安装位置用于检查换行\\AI Group', dataPath: 'C:\\Profiles\\测试工作空间\\AI Group' }),
      getStorageUsage: async () => {
        attempt += 1
        if (attempt === 1) throw new Error('test scan failure')
        await new Promise(resolve => setTimeout(resolve, 300))
        return { installation: { bytes: 524288000, status: 'complete' }, data: { bytes: 1048576, status: 'partial' } }
      },
      openAboutFolder: async () => 'test folder failure',
    }
  })
  await page.goto('/')
  await openSettings(page, '关于')
  await expect(page.locator('.about-version')).toHaveText('v0.9.8')
  await expect(page.locator('.about-details')).toContainText('Windows · x64')
  await expect(page.getByRole('alert')).toContainText('暂时无法读取信息')
  await expect(page.locator('.about-sizes')).toContainText('暂不可用')
  await page.screenshot({ path: path.join(artifacts, 'desktop-scan-error.png') })
  await page.getByRole('button', { name: '刷新占用空间' }).click()
  await expect(page.getByRole('button', { name: '刷新占用空间' })).toBeDisabled()
  await expect(page.locator('.about-sizes')).toContainText('500 MB')
  await expect(page.locator('.about-sizes')).toContainText('至少 1 MB')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByRole('status')).toContainText('部分文件未能计入')
  await page.getByRole('button', { name: '打开安装目录' }).click()
  await expect(page.getByRole('alert')).toContainText('文件夹暂时无法打开')
  await page.locator('.about-runtime summary').click()
  await expect(page.locator('.about-runtime')).toContainText('44.7.0')
})

test('unsupported browser storage is not reported as zero usage', async ({ page }) => {
  await page.addInitScript(() => { Object.defineProperty(navigator, 'storage', { value: undefined }) })
  await page.goto('/')
  await openSettings(page, '关于')
  await expect(page.locator('.about-sizes')).toContainText('浏览器未提供')
  await expect(page.locator('.about-sizes')).not.toContainText('0 B')
  await expect(page.getByRole('button', { name: '刷新占用空间' })).toBeEnabled()
})
