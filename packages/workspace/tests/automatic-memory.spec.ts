import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { openSettings, selectSettings } from './helpers/settings'

const fixture = 'http://127.0.0.1:18003'
test.use({ actionTimeout: 10_000 })

test('default automatic memory is saved, visible and can be disabled without confirmation', async ({ page, request }) => {
  const original = await (await request.get(fixture + '/api/memory/settings')).json()
  expect(original.suggest_after_run).toBe(true)
  const project = await (await request.post(fixture + '/api/projects', { data: { name: '自动记忆浏览器验证' } })).json()
  const session = await (await request.post(fixture + '/api/sessions/', { data: {
    title: '自动记录验证', project_id: project.id, model_ids: ['fixture-model-0', 'fixture-model-1'],
  } })).json()
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${session.id}"] .session-open`).click()
    await page.getByRole('button', { name: /^快速回答/ }).click()
    await page.getByLabel('消息', { exact: true }).fill('我固定在周六上午学习两小时。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await expect(page.locator('.memory-status').filter({ hasText: '已自动记录 1 条记忆' })).toBeVisible({ timeout: 30_000 })
    const saved = await (await request.get(fixture + `/api/memory/items?scope_key=${project.id}`)).json()
    expect(saved.items).toHaveLength(1)
    expect(saved.items[0]).toMatchObject({ status: 'confirmed', origin: 'automatic', content: '我固定在周六上午学习两小时。' })
    await page.locator('.memory-status').getByRole('button', { name: '管理项目记忆' }).click()
    await expect(page.getByRole('combobox', { name: '选择项目', exact: true })).toHaveText(project.name)
    await expect(page.getByRole('tab', { name: '记忆', exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.memory-item')).toContainText('自动记录')
    await page.getByRole('button', { name: '返回会话', exact: true }).click()
    await openSettings(page, '项目与记忆')
    await page.getByRole('combobox', { name: '选择项目', exact: true }).click()
    await page.getByRole('option', { name: '自动记忆浏览器验证', exact: true }).click()
    await page.getByRole('tab', { name: '记忆', exact: true }).click()
    await expect(page.getByRole('tab', { name: '已记录', exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.memory-item')).toContainText('自动记录')
    await expect(page.locator('.memory-item').getByRole('button', { name: '确认', exact: true })).toHaveCount(0)
    await expect(page.locator('.memory-item').getByRole('button', { name: '编辑', exact: true })).toBeVisible()
    await selectSettings(page, '记忆偏好')
    const automatic = page.getByRole('switch', { name: '自动记录偏好', exact: true })
    await expect(automatic).toHaveAttribute('aria-checked', 'true')
    const screenshots = logPath('automatic-memory')
    await fs.mkdir(screenshots, { recursive: true })
    for (const theme of ['light', 'dark']) {
      await selectSettings(page, '外观')
      await page.getByRole('radio', { name: theme === 'dark' ? '深色' : '浅色', exact: true }).check()
      await selectSettings(page, '记忆偏好')
      await page.screenshot({ path: path.join(screenshots, `settings-${theme}.png`), animations: 'disabled' })
    }
    await automatic.click()
    await page.getByRole('button', { name: '保存记忆设置', exact: true }).click()
    await expect(page.getByRole('status').filter({ hasText: '记忆设置已保存' })).toBeVisible()
    await page.reload()
    await expect(automatic).toHaveAttribute('aria-checked', 'false')
    expect((await (await request.get(fixture + `/api/memory/items?scope_key=${project.id}`)).json()).items).toHaveLength(1)
  } finally {
    await request.put(fixture + '/api/memory/settings', { data: original })
  }
})
