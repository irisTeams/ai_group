import { expect, test } from '@playwright/test'

const base = 'http://127.0.0.1:18003'

test('long sessions page by complete rounds and preserve reading position, draft and expanded history', async ({ page, request }) => {
  const created = await request.post(base + '/api/sessions/', {
    data: { title: '逐轮浏览往期建议', model_ids: ['fixture-model-0', 'fixture-model-1'] },
  })
  expect(created.status()).toBe(201)
  const id = (await created.json()).id
  const endpoint = '/api/sessions/' + id
  const pages: string[] = []
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  try {
    for (let round = 1; round <= 43; round++) {
      const res = await request.post(base + endpoint + '/messages', {
        data: { type: 'user', round, content: '以往的问题，第 ' + round + ' 轮。' },
      })
      expect(res.status()).toBe(201)
    }
    let failOnce = true
    await page.route('**/api/**', route => {
      const url = new URL(route.request().url())
      if (url.pathname === endpoint) {
        const before = url.searchParams.get('before_round')
        pages.push(url.searchParams.get('round_limit') + '/' + (before || 'last'))
        if (before && failOnce) {
          failOnce = false
          return route.fulfill({ status: 503, json: { detail: '暂时不可用' } })
        }
      }
      return url.pathname.startsWith('/api/') ? route.continue({ url: base + url.pathname + url.search }) : route.continue()
    })
    await page.goto('/')
    await page.locator('[data-session-id="' + id + '"] .session-open').click()
    const rounds = page.locator('.conversation-round')
    await expect(rounds).toHaveCount(20)
    await expect(rounds.first()).toContainText('以往的问题，第 24 轮。')
    expect(pages).toContain('20/last')
    const input = page.getByRole('textbox', { name: '消息', exact: true })
    await input.fill('根据以上讨论，下一步做什么？')
    const earlier = page.locator('.earlier-rounds button')
    await expect(earlier).toContainText('还有 23 轮')
    await earlier.click()
    await expect(page.getByText('较早的对话加载失败，请重试')).toBeVisible()
    await expect(rounds).toHaveCount(20)
    const y = await rounds.first().evaluate(el => el.getBoundingClientRect().top)
    await earlier.click()
    await expect(rounds).toHaveCount(40)
    await expect(earlier).toContainText('还有 3 轮')
    await expect.poll(() => rounds.nth(20).evaluate((el, start) => Math.abs(el.getBoundingClientRect().top - start), y)).toBeLessThan(3)
    await earlier.click()
    await expect(earlier).toHaveCount(0)
    await expect(rounds).toHaveCount(43)
    await expect(rounds.first()).toContainText('以往的问题，第 1 轮。')
    await expect(input).toHaveValue('根据以上讨论，下一步做什么？')
    expect(pages.slice(-3)).toEqual(['20/24', '20/24', '20/4'])
    await page.getByRole('button', { name: '回到最新消息' }).click()
    const terminal = page.waitForResponse(response => {
      const url = new URL(response.url())
      return url.pathname === endpoint && url.searchParams.has('round_limit') && response.ok()
    })
    await page.getByRole('button', { name: '发送消息' }).click()
    await terminal
    await expect(page.getByRole('button', { name: /查看讨论过程/ })).toBeVisible({ timeout: 30_000 })
    await expect(rounds).toHaveCount(44)
    await expect(rounds.last()).toContainText('根据以上讨论')
    await expect(rounds.first()).toContainText('以往的问题，第 1 轮。')
    expect(errors).toEqual([])
  } finally {
    await request.delete(base + endpoint)
  }
})
