import { expect, test } from '@playwright/test'

test('a delayed terminal snapshot cannot erase a subsequently accepted round', async ({ page }) => {
  const fixture = 'http://127.0.0.1:18003'
  let sessionId = ''
  let terminalHeld = false
  let holdOnce = true
  let releaseSnapshot!: () => void
  const gate = new Promise<void>(resolve => { releaseSnapshot = resolve })
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    const target = fixture + url.pathname + url.search
    if (url.pathname === '/api/discussion/start') sessionId = route.request().postDataJSON().session_id
    if (holdOnce && sessionId && url.pathname === '/api/sessions/' + sessionId && route.request().method() === 'GET') {
      const response = await route.fetch({ url: target })
      const snapshot = await response.json()
      if (!snapshot.is_discussing && snapshot.message_count > 1) {
        holdOnce = false
        terminalHeld = true
        await gate
      }
      await route.fulfill({ response })
      return
    }
    await route.continue({ url: target })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  await page.getByRole('button', { name: /^对话模式：/ }).click()
  await page.getByRole('option', { name: /多模型讨论/ }).click()
  await page.getByLabel('消息', { exact: true }).fill('第一轮：比较课程方案。')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  await expect.poll(() => terminalHeld, { timeout: 30_000 }).toBe(true)
  await page.getByLabel('消息', { exact: true }).fill('第二轮：补充每周时间约束。')
  const accepted = page.waitForResponse(response => response.url().includes('/api/discussion/start'))
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  expect((await accepted).status()).toBe(202)
  await expect(page.getByText('第二轮：补充每周时间约束。', { exact: true })).toBeVisible()
  const delivered = page.waitForResponse(response => new URL(response.url()).pathname === '/api/sessions/' + sessionId)
  releaseSnapshot()
  await (await delivered).finished()
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  // Inspect immediately: waiting for the second round's final refresh would hide this regression.
  expect(await page.getByText('第二轮：补充每周时间约束。', { exact: true }).count()).toBe(1)
  await expect(page.locator('.final-answer')).toHaveCount(2, { timeout: 30_000 })
})
