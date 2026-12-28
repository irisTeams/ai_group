import { openSettings, selectSettings } from './helpers/settings'
import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

test('project and settings pages stay centered and settings controls support keyboard and retry', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  let saves = 0
  let settings = { ready: true, has_api_key: false, deepseek_enabled: false }
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname === '/api/research/settings') {
      if (route.request().method() === 'PUT') {
        if (++saves === 1) return route.fulfill({ status: 503, json: { detail: '设置暂时无法保存，请重试。' } })
        const payload = route.request().postDataJSON()
        settings = { ...settings, deepseek_enabled: payload.deepseek_enabled, has_api_key: !!payload.api_key }
      }
      return route.fulfill({ json: settings })
    }
    return route.continue({ url: 'http://127.0.0.1:18003' + url.pathname + url.search })
  })
  await page.addInitScript(() => localStorage.setItem('ai_group_sidebar_tab', 'projects'))
  const screenshots = logPath('centered-pages')
  await fs.mkdir(screenshots, { recursive: true })
  await page.goto('/')
  const space = page.getByRole('combobox', { name: '选择项目', exact: true })
  await space.focus()
  await space.press('ArrowDown')
  await space.press('End')
  await space.press('Enter')
  await expect(page.getByRole('button', { name: '编辑档案', exact: true })).toBeVisible()

  const captureWidths = async (section: string) => {
    for (const width of [1920, 1440, 1024, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1080 })
      if (width === 390) {
        const collapse = page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true })
        if (await collapse.isVisible()) await collapse.click()
      }
      const layout = await page.locator('.workspace-page').evaluate(el => {
        el.scrollTop = 0
        const outer = el.getBoundingClientRect()
        const head = el.querySelector('.page-head')!.getBoundingClientRect()
        const body = el.querySelector('.page-body')!.getBoundingClientRect()
        return { offset: body.x + body.width / 2 - outer.x - el.clientWidth / 2,
          aligned: Math.abs(head.x - body.x), overflow: el.scrollWidth - el.clientWidth }
      })
      expect(Math.abs(layout.offset)).toBeLessThanOrEqual(1)
      expect(layout.aligned).toBeLessThanOrEqual(1)
      expect(layout.overflow).toBeLessThanOrEqual(1)
      await page.screenshot({ path: path.join(screenshots, `${section}-${width}.png`), animations: 'disabled' })
    }
    await page.setViewportSize({ width: 1440, height: 1080 })
    const expand = page.getByRole('button', { name: '展开侧栏', exact: true })
    if (await expand.isVisible()) await expand.click()
  }
  await captureWidths('projects')
  await page.getByRole('tab', { name: '项目档案', exact: true }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('tab', { name: '记忆', exact: true })).toHaveAttribute('aria-selected', 'true')
  await openSettings(page, '联网搜索')
  const key = page.getByLabel('DeepSeek API 密钥')
  await expect(key).toBeVisible()
  await captureWidths('settings')
  await key.fill('local-fixture')
  const enabled = page.getByRole('switch', { name: 'DeepSeek 备用搜索', exact: true })
  await enabled.focus()
  await enabled.press('Space')
  await expect(enabled).toBeChecked()
  const save = page.getByRole('button', { name: '保存设置', exact: true })
  await save.click()
  await expect(page.getByRole('alert')).toContainText('设置暂时无法保存')
  await expect(save).toBeEnabled()
  await save.click()
  await expect(page.getByRole('status').filter({ hasText: '设置已保存' })).toBeVisible()
  await expect(save).toBeDisabled()
  expect(settings.has_api_key).toBe(true)
  expect(settings.deepseek_enabled).toBe(true)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.locator('.sidebar')).toBeHidden()
  await selectSettings(page, '记忆偏好')
  const memory = page.getByRole('switch', { name: '使用长期记忆', exact: true })
  const before = await memory.getAttribute('aria-checked')
  await memory.focus()
  await memory.press('Space')
  await expect(memory).toHaveAttribute('aria-checked', before === 'true' ? 'false' : 'true')
  await page.getByRole('button', { name: '保存记忆设置', exact: true }).scrollIntoViewIfNeeded()
  await page.screenshot({ path: path.join(screenshots, 'memory-settings-390.png'), animations: 'disabled' })
  expect(errors).toEqual([])
})
