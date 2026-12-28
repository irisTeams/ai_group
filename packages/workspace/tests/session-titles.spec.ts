import { expect, test } from '@playwright/test'

const fixture = 'http://127.0.0.1:18003'
const generatedTitle = '学习安排与预算规划'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
})

test('chief asynchronously titles the first question after chat ends, across navigation and reload', async ({ page, request }) => {
  await page.goto('/')
  const created = page.waitForResponse(response => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/sessions/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  const sessionId = (await (await created).json()).id
  await expect(page.locator('.breadcrumb-current')).toHaveText('新讨论')
  await page.getByRole('button', { name: '选择模型', exact: true }).click()
  await page.getByRole('button', { name: '由研究模型乙汇总' }).click()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  await page.getByLabel('消息', { exact: true }).fill('标题异步验证：如何安排学习时间并控制预算？')
  const accepted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/discussion/start')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  expect((await accepted).status()).toBe(202)
  await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + sessionId)).json()).is_discussing).toBe(false)
  const beforeTitle = await (await request.get(fixture + '/api/sessions/')).json()
  expect(beforeTitle.items.find((item: { id: string }) => item.id === sessionId).title_status).toBe('running')
  await page.getByRole('button', { name: /课程选择与学习安排/ }).first().click()
  await expect(page.locator('.breadcrumb-current')).toHaveText('课程选择与学习安排')
  const titleButton = page.locator(`[data-session-id="${sessionId}"] .session-open`)
  await expect(titleButton.locator('.session-title')).toHaveText(generatedTitle, { timeout: 15_000 })
  await titleButton.click()
  await expect(page.locator('.breadcrumb-current')).toHaveText(generatedTitle)
  await page.reload()
  await expect(page.locator('.breadcrumb-current')).toHaveText(generatedTitle)
  await page.getByLabel('消息', { exact: true }).fill('接下来讨论一个完全不同的话题。')
  const nextAccepted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/discussion/start')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  expect((await nextAccepted).status()).toBe(202)
  await expect(page.locator('.breadcrumb-current')).toHaveText(generatedTitle)
  await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + sessionId)).json()).is_discussing).toBe(false)
  const inputs = await (await request.get(fixture + '/__test/inputs')).json()
  const titleCalls = inputs.filter((item: { input: string }) => item.input.includes('first_question') && item.input.includes('标题异步验证：'))
  expect(titleCalls).toHaveLength(1)
  expect(titleCalls[0].model).toBe('研究模型乙')
})

test('manual sidebar rename wins while the model title is still pending', async ({ page, request }) => {
  await page.goto('/')
  const created = page.waitForResponse(response => response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/sessions/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  const sessionId = (await (await created).json()).id
  await page.getByLabel('消息', { exact: true }).fill('标题异步验证：保留我手动起的名字。')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  await expect.poll(async () => {
    const data = await (await request.get(fixture + '/api/sessions/')).json()
    return data.items.find((item: { id: string }) => item.id === sessionId).title_status
  }).toBe('running')
  const row = page.locator(`[data-session-id="${sessionId}"]`)
  await row.hover()
  await row.getByRole('button', { name: '重命名 新讨论', exact: true }).click()
  await page.getByLabel('会话名称', { exact: true }).fill('我的学习笔记')
  await page.getByLabel('会话名称', { exact: true }).press('Enter')
  await expect(page.locator('.breadcrumb-current')).toHaveText('我的学习笔记')
  // The title client is intentionally delayed past the ordinary chat stream.
  await page.waitForTimeout(8500)
  const session = await (await request.get(fixture + '/api/sessions/' + sessionId)).json()
  expect(session.title).toBe('我的学习笔记')
  await page.reload()
  await expect(page.locator('.breadcrumb-current')).toHaveText('我的学习笔记')
})
