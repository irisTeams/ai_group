import { expect, test } from '@playwright/test'

const fixture = 'http://127.0.0.1:18003'
for (const accepted of [true, false]) {
  for (const returnToOrigin of [true, false]) {
    test(`late ${accepted ? 'acceptance' : 'failure'} stays in its session after A-B${returnToOrigin ? '-A' : ''}`, async ({ page, request }) => {
      const create = async (title: string) => {
        const response = await request.post(fixture + '/api/sessions/', { data: { title, model_ids: ['fixture-model-0', 'fixture-model-1'] } })
        expect(response.status()).toBe(201)
        return (await response.json()).id as string
      }
      const origin = await create('迟到响应 A')
      const other = await create('独立草稿 B')
      let held = false
      let attempts = 0
      let release!: () => void
      const gate = new Promise<void>(resolve => { release = resolve })
      await page.route('**/api/**', async route => {
        const url = new URL(route.request().url())
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const target = fixture + url.pathname + url.search
        if (url.pathname === '/api/discussion/start') {
          attempts++
          const response = accepted ? await route.fetch({ url: target }) : undefined
          held = true
          await gate
          if (response) await route.fulfill({ response })
          else await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: '模拟受理失败' }) })
          return
        }
        await route.continue({ url: target })
      })
      const open = async (id: string) => {
        const session = page.locator(`[data-session-id="${id}"] .session-open`)
        await session.click()
        await expect(session).toHaveAttribute('aria-current', 'page')
      }
      const question = `会话隔离 ${accepted}-${returnToOrigin}：请比较学习方案。`
      try {
        await page.goto('/')
        await open(origin)
        await page.getByLabel('消息', { exact: true }).fill(question)
        await page.getByRole('button', { name: '发送消息', exact: true }).click()
        await expect.poll(() => held).toBe(true)
        await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
        await open(other)
        if (returnToOrigin) await open(origin)
        release()
        if (accepted) {
          await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + origin)).json()).is_discussing,
            { timeout: 30_000 }).toBe(false)
        }
        await expect(page.getByLabel('消息', { exact: true })).toBeEnabled()
        if (!returnToOrigin) {
          await expect(page.getByText(question, { exact: true })).toHaveCount(0)
          await expect(page.getByLabel('消息', { exact: true })).toHaveValue('')
          await page.getByLabel('消息', { exact: true }).fill('B 的独立草稿')
          await open(origin)
        }
        if (accepted) {
          await expect(page.getByText(question, { exact: true })).toBeVisible()
          await expect(page.locator('.final-answer')).toHaveCount(1)
          const snapshot = await (await request.get(fixture + '/api/research/sessions/' + origin)).json()
          expect(snapshot.runs).toHaveLength(1)
        } else {
          await expect(page.getByLabel('消息', { exact: true })).toHaveValue(question)
          const session = await (await request.get(fixture + '/api/sessions/' + origin)).json()
          expect(session.messages).toHaveLength(0)
        }
        if (!returnToOrigin) {
          await open(other)
          await expect(page.getByLabel('消息', { exact: true })).toHaveValue('B 的独立草稿')
        }
        expect(attempts).toBe(1)
      } finally {
        release()
        for (const id of [origin, other]) {
          await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + id)).json()).is_discussing,
            { timeout: 30_000 }).toBe(false)
          expect((await request.delete(fixture + '/api/sessions/' + id)).status()).toBe(200)
        }
      }
    })
  }
}
