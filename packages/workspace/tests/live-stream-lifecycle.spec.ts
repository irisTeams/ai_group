import { expect, test, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import http, { type ServerResponse } from 'node:http'

const fixture = 'http://127.0.0.1:18003'
async function expectPartialProposals(page: Page) {
  // The proposal carousel mounts the selected model, not both bodies at once.
  for (const name of ['研究模型甲', '研究模型乙']) {
    await page.locator('.proposal-tabs button').filter({ hasText: name }).click()
    await expect(page.getByText('已生成的部分分析🙂。', { exact: true })).toBeVisible()
  }
}
async function networkProxy() {
  let offline = false
  const streams = new Set<ServerResponse>()
  const server = http.createServer((request, response) => {
    if (offline) { request.socket.destroy(); return }
    const upstream = http.request(fixture + request.url, { method: request.method, headers: request.headers }, remote => {
      response.writeHead(remote.statusCode || 502, remote.headers)
      remote.pipe(response)
    })
    upstream.on('error', () => response.destroy())
    if (request.url?.includes('/stream/')) streams.add(response)
    response.on('close', () => { streams.delete(response); upstream.destroy() })
    request.pipe(upstream)
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const address = server.address() as { port: number }
  return {
    url: `http://127.0.0.1:${address.port}`,
    disconnect() { offline = true; for (const response of streams) response.destroy() },
    restore() { offline = false },
    async close() { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())) },
  }
}
async function observe(page: Page, api = fixture) {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    return url.pathname.startsWith('/api/')
      ? route.continue({ url: api + url.pathname + url.search }) : route.continue()
  })
  // Observe real network EventSource events; do not substitute a fake transport.
  await page.addInitScript(() => {
    const probe = { ids: [] as string[], errors: 0 }
    Object.assign(window, { lifecycleProbe: probe })
    const NativeStream = window.EventSource
    window.EventSource = class extends NativeStream {
      constructor(url: string | URL, options?: EventSourceInit) {
        super(url, options)
        this.addEventListener('message', event => { if (event.lastEventId) probe.ids.push(event.lastEventId) })
        this.addEventListener('error', () => { probe.errors++ })
      }
    }
  })
}

for (const cancel of [false, true]) {
  test(`two live windows converge after network loss and ${cancel ? 'cancellation' : 'completion'}`, async ({ page, browser, request }) => {
    const key = 'lifecycle-fixture-' + randomUUID().replaceAll('-', '')
    const created = await request.post(fixture + '/api/sessions/', { data: {
      title: key, model_ids: ['fixture-model-0', 'fixture-model-1'], use_memory: false, recall_history: false,
    } })
    expect(created.status()).toBe(201)
    const sessionId = (await created.json()).id as string
    await request.post(fixture + '/__test/gates/' + key)
    const observerContext = await browser.newContext()
    const network = await networkProxy()
    const observer = await observerContext.newPage()
    const errors: string[] = []
    page.on('pageerror', error => errors.push(error.message))
    observer.on('pageerror', error => errors.push(error.message))
    try {
      await observe(page)
      await observe(observer, network.url)
      await page.goto('/')
      await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
      await page.getByLabel('消息', { exact: true }).fill(key + ' 请在预算内比较课程。')
      const accepted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/discussion/start' && response.status() === 202)
      await page.getByRole('button', { name: '发送消息', exact: true }).click()
      const runId = (await (await accepted).json()).run_id as string
      await expect.poll(async () => (await (await request.get(fixture + '/__test/gates/' + key)).json()).entered).toBe(2)
      await expectPartialProposals(page)
      await observer.goto('http://127.0.0.1:18004/')
      await observer.locator(`[data-session-id="${sessionId}"] .session-open`).click()
      await expectPartialProposals(observer)
      await expect(observer.getByRole('button', { name: '停止生成', exact: true })).toBeVisible()
      await observer.getByLabel('消息', { exact: true }).fill('只属于旁观窗口的下一轮草稿')
      // Chromium offline emulation can leave an established SSE connection
      // alive. Cut the observer's real response socket and reject new requests.
      network.disconnect()
      await expect.poll(() => observer.evaluate(() => (window as unknown as { lifecycleProbe: { errors: number } }).lifecycleProbe.errors)).toBeGreaterThan(0)
      if (cancel) {
        await page.getByRole('button', { name: '停止生成', exact: true }).click()
        await expect.poll(async () => (await (await request.get(fixture + '/api/research/sessions/' + sessionId)).json()).runs[0].status).toBe('cancelling')
        await expect(page.getByRole('button', { name: '正在停止', exact: true })).toBeDisabled()
      }
      await request.post(fixture + '/__test/gates/' + key + '/release')
      await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 30_000 })
      const snapshot = await (await request.get(fixture + '/api/research/sessions/' + sessionId)).json()
      expect(snapshot.runs).toHaveLength(1)
      expect(snapshot.runs[0].id).toBe(runId)
      expect(snapshot.runs[0].status).toBe(cancel ? 'cancelled' : 'done')
      const callsBeforeReconnect = (await (await request.get(fixture + '/__test/inputs')).json())
        .filter((input: { input: string; method: string }) => input.method === 'stream' && input.input.includes(key)).length
      expect(callsBeforeReconnect).toBe(cancel ? 2 : 5)
      network.restore()
      await expect(observer.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 25_000 })
      await expect(observer.getByLabel('消息', { exact: true })).toHaveValue('只属于旁观窗口的下一轮草稿')
      if (cancel) {
        await expect(observer.locator('.run-notice')).toContainText('已停止')
        await expectPartialProposals(observer)
        await expect(observer.locator('.final-answer')).toHaveCount(0)
      } else {
        await expect(observer.locator('.final-answer')).toBeVisible()
        await expect(observer.locator('.final-answer')).toHaveText(await page.locator('.final-answer').innerText(), { useInnerText: true })
      }
      await observer.reload()
      await observer.locator(`[data-session-id="${sessionId}"] .session-open`).click()
      const saved = await (await request.get(fixture + '/api/sessions/' + sessionId)).json()
      expect(saved.is_discussing).toBe(false)
      expect(saved.messages.filter((message: { type: string }) => message.type === 'user')).toHaveLength(1)
      expect(saved.messages.filter((message: { type: string }) => message.type === 'ai')).toHaveLength(cancel ? 2 : 5)
      expect((await (await request.get(fixture + '/__test/inputs')).json())
        .filter((input: { input: string; method: string }) => input.method === 'stream' && input.input.includes(key))).toHaveLength(callsBeforeReconnect)
      expect(errors).toEqual([])
    } finally {
      await request.post(fixture + '/__test/gates/' + key + '/release')
      await observerContext.close()
      await network.close()
    }
  })
}
