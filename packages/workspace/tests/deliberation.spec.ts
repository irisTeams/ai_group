import { expect, test } from '@playwright/test'
import { logPath } from '../playwright.paths'
import fs from 'node:fs/promises'

const fixture = 'http://127.0.0.1:18003'
test('claim responses and unresolved evidence remain visible after reload', async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  await page.getByRole('button', { name: /^对话模式：/ }).click()
  await page.getByRole('option', { name: /多模型讨论/ }).click()
  await page.getByLabel('消息', { exact: true }).fill('本轮校验质疑回应：请核查课程是否满足预算。')
  const started = page.waitForResponse(response => response.url().includes('/api/discussion/start') && response.status() === 202)
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  const receipt = await (await started).json()
  await expect(page.locator('.final-answer')).toBeVisible({ timeout: 40_000 })
  await page.getByRole('button', { name: /查看讨论过程/ }).click()
  await expect(page.locator('.debate-entry summary').filter({ hasText: '回应质疑' })).toHaveCount(2)
  await expect(page.getByText('仍有 2 项质疑待跟进。', { exact: false })).toBeVisible()
  const snapshot = await (await fetch(fixture + '/api/research/sessions/' + receipt.session_id)).json()
  expect(snapshot.runs[0].stats.deliberation.pending_verification_claim_ids).toHaveLength(2)
  const plan = snapshot.runs[0].stats.deliberation.review_assignments
  expect(plan).toHaveLength(2)
  for (const step of plan) {
    expect(step.reviewer_id).not.toBe(step.target_id)
    expect(step.completed).toBe(true)
  }
  const reviewNames = page.locator('.debate-entry .review-target')
  await expect(reviewNames).toHaveCount(2)
  await expect(page.locator('.debate-entry .review-focus')).toHaveCount(2)
  const names = await reviewNames.allInnerTexts()
  expect(new Set(names).size).toBe(2)
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 })
    if (width === 390) await page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true }).click()
    expect(await reviewNames.evaluateAll(elements => elements.every(el =>
      el.scrollWidth <= el.clientWidth + 1 && !el.textContent?.includes('历史模型')))).toBe(true)
    const response = page.locator('.debate-entry').filter({ hasText: '回应质疑' }).first()
    await response.locator('summary').click()
    await expect(response.locator('.debate-content')).toContainText('待核实')
    await fs.mkdir(logPath('deliberation-e2e'), { recursive: true })
    await page.screenshot({ path: logPath('deliberation-e2e', `responses-${width}.png`), fullPage: true, animations: 'disabled' })
    await response.locator('summary').click()
  }
  await page.setViewportSize({ width: 1366, height: 900 })
  await page.reload()
  await page.locator(`[data-session-id="${receipt.session_id}"] .session-open`).click()
  await page.getByRole('button', { name: /查看讨论过程/ }).click()
  await expect(page.locator('.debate-entry summary').filter({ hasText: '回应质疑' })).toHaveCount(2)
  await expect(page.getByText('仍有 2 项质疑待跟进。', { exact: false })).toBeVisible()
  await expect(reviewNames).toHaveText(names)
  const persisted = await (await fetch(fixture + '/api/sessions/' + receipt.session_id)).json()
  expect(persisted.messages.filter((message: { type: string }) => message.type === 'ai')).toHaveLength(7)
})
