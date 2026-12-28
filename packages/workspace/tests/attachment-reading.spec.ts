import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { openSettings } from './helpers/settings'

const fixture = 'http://127.0.0.1:18003'
test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
})

test('round budget modes persist and stay readable in both themes', async ({ page, request }) => {
  const original = await (await request.get(fixture + '/api/research/budget')).json()
  await page.goto('/')
  await expect(page.locator('.app-shell')).toBeVisible()
  await openSettings(page, '讨论预算')
  await expect(page.getByRole('button', { name: /不限整轮预算/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('每轮估算 Token 上限', { exact: false })).toHaveCount(0)
  await expect(page.getByLabel('单次输出 Token 上限', { exact: false })).toHaveValue('16384')
  await page.getByRole('button', { name: /自定义预算/ }).click()
  await page.getByLabel('每轮估算 Token 上限', { exact: false }).fill('500000')
  await page.getByRole('button', { name: '保存预算', exact: true }).click()
  await expect(page.getByText('预算已保存，从下一轮开始生效。')).toBeVisible()
  await page.reload()
  await expect(page.locator('.settings-workspace')).toBeVisible()
  await openSettings(page, '讨论预算')
  await expect(page.getByLabel('每轮估算 Token 上限', { exact: false })).toHaveValue('500000')
  await page.getByRole('button', { name: /不限整轮预算/ }).click()
  await page.getByRole('button', { name: '保存预算', exact: true }).click()
  await expect(page.getByText('预算已保存，从下一轮开始生效。')).toBeVisible()
  const directory = logPath('attachment-reading-ui')
  await fs.mkdir(directory, { recursive: true })
  for (const [theme, width] of [['light', 1366], ['dark', 390]] as const) {
    if (theme === 'dark') await page.getByRole('button', { name: '切换深色模式' }).click()
    await page.setViewportSize({ width, height: 960 })
    await page.keyboard.press('Escape')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.getByRole('button', { name: /不限整轮预算/ })).toHaveAttribute('aria-pressed', 'true')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: path.join(directory, `budget-${theme}.png`), fullPage: true, animations: 'disabled' })
  }
  await request.put(fixture + '/api/research/budget', { data: original })
})

test('long attachments upload, preview in pages, and report actual reading mode', async ({ page, request }) => {
  const receipt = await request.post(fixture + '/api/sessions/', { data: { title: '长文件阅读验证', model_ids: ['fixture-model-0'] } })
  const sessionId = (await receipt.json()).id
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
    await page.getByRole('button', { name: /^快速回答/ }).click()
    await page.locator('input[type=file]').setInputFiles({ name: 'report.md', mimeType: 'text/markdown', buffer: Buffer.from('ordinary evidence\n'.repeat(6000) + '\nZebraPin: 879421') })
    await expect(page.getByRole('button', { name: '预览 report.md' })).toBeEnabled()
    await page.getByRole('button', { name: '预览 report.md' }).click()
    await expect(page.getByRole('dialog')).not.toContainText('ZebraPin')
    while (await page.getByRole('button', { name: '继续预览正文', exact: true }).count()) {
      await page.getByRole('button', { name: '继续预览正文', exact: true }).click()
      await expect(page.getByRole('button', { name: '正在加载…', exact: true })).toHaveCount(0)
    }
    await expect(page.getByRole('dialog')).toContainText('ZebraPin: 879421')
    await page.keyboard.press('Escape')
    await page.getByLabel('消息', { exact: true }).fill('What is ZebraPin?')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const reading = page.locator('.attachment-reading').first()
    await expect(reading).toBeVisible({ timeout: 40000 })
    await reading.locator('summary').click()
    await expect(reading).toContainText('全文已提供')
    const calls = await (await request.get(fixture + '/__test/inputs')).json()
    expect(calls.some((call: { input: string }) => call.input.includes('879421'))).toBe(true)
  } finally {
    await request.delete(fixture + '/api/sessions/' + sessionId)
  }
})
