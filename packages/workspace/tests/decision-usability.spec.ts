import { expect, test } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

const base = 'http://127.0.0.1:18003'

test('a large sidebar renders in batches but searches all previously loaded titles and previews', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.session.phase = 'done'
  const items = Array.from({ length: 1200 }, (_, i) => ({
    ...data.session, messages: undefined, id: i ? 'older-' + i : data.session.id,
    title: '归档讨论第 ' + i + ' 条', preview: i === 1199 ? '两年前的定制课程' : '方案比较',
    updated_at: new Date(Date.UTC(2026, 0, 1, 0, -i)).toISOString(),
  }))
  let requests = 0
  await page.route('**/api/sessions/', route => { requests++; return route.fulfill({ json: { items } }) })
  await page.goto('/')
  const rows = page.locator('.session-list .session-item')
  await expect(rows).toHaveCount(60)
  await expect(page.locator('.final-answer')).toBeVisible()
  expect(requests).toBe(1)
  await page.locator('.session-list').evaluate(list => { list.scrollTop = list.scrollHeight })
  await expect(rows).toHaveCount(120)
  const search = page.getByRole('textbox', { name: '搜索会话' })
  await search.fill('定制课程')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toHaveAttribute('data-session-id', 'older-1199')
  await search.clear()
  await expect(rows).toHaveCount(60)
  await expect(rows.first()).toHaveAttribute('data-session-id', data.session.id)
})

test('copying a recommendation preserves citation numbers without appending private evidence', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  const run = data.snapshot.runs[0]!
  data.session.is_discussing = false
  data.session.phase = 'done'
  run.status = 'done'
  const answer = data.session.messages!.at(-1)!
  answer.content = '请先试学 [来源 1]，控制预算 [来源 3]，下周复盘 [来源 4]。'
  answer.metadata!.citation_ids = ['W000000000001', 'D000000000002', 'M000000000003', 'H000000000004']
  const origin = { run_id: run.id, model_id: 'shared', locator: {}, excerpt: '不额外复制的私有原文', retrieved_at: run.created_at }
  data.snapshot.sources.push(
    { ...origin, id: 'W000000000001', title: '学校官网', url: 'https://example.org/course', kind: 'web' },
    { ...origin, id: 'M000000000003', title: '私有预算', url: '', kind: 'memory' },
    { ...origin, id: 'H000000000004', title: '私有标题', url: '', kind: 'history' },
    { ...origin, id: 'W000000000009', title: '未引用网页', url: 'https://example.org/other', kind: 'web' },
  )
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (text: string) =>
      Object.assign(window, { copiedNote: text }) } })
  })
  await page.goto('/')
  const final = page.locator('.final-answer')
  await expect(final).toContainText('综合建议')
  const top = (await final.boundingBox())!.y
  expect((await page.locator('.process-bar').boundingBox())!.y).toBeGreaterThan(top)
  await final.getByRole('button', { name: '复制回答与来源' }).click()
  const copied = await page.evaluate(() => (window as unknown as { copiedNote: string }).copiedNote)
  expect(copied).toContain('[来源 1] 学校官网 · https://example.org/course')
  expect(copied).toContain('[来源 3] 本地记忆')
  expect(copied).toContain('[来源 4] 历史会话')
  expect(copied).not.toMatch(/私有|其他|未引用|0000000|来源 2/)
})

test('automatic search preserves the draft and deleting a session clears private choices', async ({ page, request }) => {
  const title = '草稿边界验证'
  const created = await request.post(base + '/api/sessions/', {
    data: { title, model_ids: ['fixture-model-0', 'fixture-model-1'], use_memory: false },
  })
  const id = (await created.json()).id
  try {
    await page.route('**/api/**', route => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/research/settings') {
        return route.fulfill({ json: { enabled: false, channels: [], ready: false } })
      }
      return url.pathname.startsWith('/api/') ? route.continue({ url: base + url.pathname + url.search }) : route.continue()
    })
    await page.goto('/')
    const item = page.locator('[data-session-id="' + id + '"]')
    await item.locator('.session-open').click()
    const input = page.getByRole('textbox', { name: '消息', exact: true })
    const toggle = page.getByRole('switch', { name: '联网搜索', exact: true })
    const send = page.getByRole('button', { name: '发送消息', exact: true })
    await input.fill('这条草稿仅用于本会话')
    await toggle.click()
    await expect(toggle).toBeChecked()
    await expect(page.getByRole('button', { name: '设置联网搜索' })).toHaveCount(0)
    await expect(input).toHaveValue('这条草稿仅用于本会话')
    await expect(send).toBeEnabled()
    await toggle.click()
    await expect(send).toBeEnabled()
    await toggle.click()
    await item.hover()
    await item.getByRole('button', { name: '删除 ' + title }).click()
    await page.getByRole('dialog').getByRole('button', { name: '删除会话', exact: true }).click()
    await expect(item).toHaveCount(0)
    await expect(input).toHaveValue('')
    await expect(toggle).not.toBeChecked()
    await expect(page.getByRole('button', { name: /^决策建议/ })).toHaveAttribute('aria-pressed', 'true')
  } finally {
    await request.delete(base + '/api/sessions/' + id)
  }
})
