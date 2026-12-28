import { expect, test, type Page } from '@playwright/test'
import { installLongConversation, longConversation } from './fixtures/longConversation'

async function installChat(page: Page, running = false) {
  const data = await installLongConversation(page, 1)
  if (!running) {
    data.session.is_discussing = false
    data.session.phase = 'done'
    data.snapshot.runs[0]!.status = 'done'
  }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!path.startsWith('/api/')) return route.continue()
    if (path.startsWith('/api/sessions/') || path.startsWith('/api/research/sessions/')) return route.fallback()
    if (path === '/api/models/configs') return route.fulfill({ json: { items: data.session.model_ids.map((id, index) => ({
      id, name: '测试模型' + index, model_name: id, enabled: true, has_api_key: true, is_chief_judge: !index, provider_id: 'fixture',
    })) } })
    if (path === '/api/memory/settings') return route.fulfill({ json: { enabled: false, recall_history: false } })
    if (path === '/api/attachments/capabilities') return route.fulfill({ json: { max_files: 4, groups: [] } })
    return route.fulfill({ json: { items: [] } })
  })
  return data
}

const streams = (page: Page) => page.evaluate(() =>
  (window as unknown as { conversationStreams: unknown[] }).conversationStreams.length)

async function openChat(page: Page) {
  await page.goto('/')
  await expect(page.locator('#app:not([inert]) .chat-area')).toBeVisible()
}

async function event(page: Page, payload: Record<string, unknown>) {
  await page.evaluate(payload => {
    const { conversationStream } = window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }
    conversationStream.onmessage(new MessageEvent('message', { data: JSON.stringify(payload) }))
  }, payload)
}

test('returning to the same workspace merges new replies without losing the draft or refreshing unchanged history', async ({ page }) => {
  const data = await installChat(page)
  const detail = '/api/sessions/' + data.session.id
  let reads = 0
  page.on('request', request => { if (new URL(request.url()).pathname === detail) reads++ })
  await openChat(page)
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('这条草稿留在本窗口')
  const activate = async () => {
    const pending = page.waitForResponse('**/api/sessions/')
    await page.evaluate(() => {
      window.dispatchEvent(new Event('blur'))
      window.dispatchEvent(new Event('focus'))
    })
    await (await pending).finished()
  }
  await activate()
  expect(reads).toBe(1)
  const next = longConversation(2)
  Object.assign(data.session, next.session, { is_discussing: false, phase: 'done' })
  Object.assign(data.snapshot, next.snapshot)
  data.snapshot.runs.at(-1)!.status = 'done'
  await activate()
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await expect(input).toHaveValue('这条草稿留在本窗口')
  expect(reads).toBe(2)
  data.session.is_discussing = true
  data.snapshot.runs.at(-1)!.status = 'running'
  await activate()
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeEnabled()
  expect(await streams(page)).toBe(1)
  await expect(input).toHaveValue('这条草稿留在本窗口')
})

test('only a confirmed cross-window deletion clears history and leaves the local draft intact', async ({ page }) => {
  const { session } = await installChat(page)
  await openChat(page)
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  await input.fill('未发送的补充说明')
  await page.route('**/api/sessions/', route => route.fulfill({ json: { items: [] } }))
  const target = '/api/sessions/' + session.id
  let status = 503
  await page.route(url => url.pathname === target, route =>
    route.fulfill({ status, json: { detail: status === 404 ? '会话不存在' : '服务暂不可用' } }))
  const refresh = async () => {
    const read = page.waitForResponse(response => new URL(response.url()).pathname === target)
    await page.evaluate(() => {
      window.dispatchEvent(new Event('blur'))
      window.dispatchEvent(new Event('focus'))
    })
    const response = await read
    expect(response.status()).toBe(status)
    expect(new URL(response.url()).searchParams.get('round_limit')).toBe('1')
    await response.finished()
  }
  await refresh()
  await expect(page.getByText('暂时无法同步会话', { exact: true })).toBeVisible()
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  await expect(input).toHaveValue('未发送的补充说明')
  status = 404
  await refresh()
  await expect(page.locator('.conversation-round')).toHaveCount(0)
  await expect(page.getByText('会话已删除，草稿已保留', { exact: true })).toBeVisible()
  await expect(input).toHaveValue('未发送的补充说明')
})

test('validation and network failures preserve the draft, actionable details and retry identity', async ({ page }) => {
  await installChat(page)
  const attempts: string[] = []
  const responses = [
    { status: 422, json: { detail: [{ loc: ['body', 'api_key'], type: 'string_too_long', ctx: { max_length: 512 },
      msg: 'Invalid string: HIDDEN_INPUT', input: 'HIDDEN_INPUT' }] } },
    { status: 422, json: { detail: { message: { error: 'HIDDEN_INPUT' } } } },
    { status: 503, json: { detail: '连接异常 Authorization: Bearer HIDDEN_INPUT' } },
    { status: 409, json: { detail: { message: '项目已归档，请先恢复项目' } } },
    { status: 202, body: '<html>HIDDEN_INPUT</html>' },
    { status: 202, body: '' },
    { status: 202, json: { run_id: 'broken' } },
  ]
  await page.route('**/api/discussion/start', route => {
    attempts.push(route.request().postDataJSON().request_id)
    const response = responses.shift()
    return response ? route.fulfill(response) : route.abort('failed')
  })
  await openChat(page)
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  const draft = '  保留完整问题和空白  '
  await input.fill(draft)
  for (const expected of ['API 密钥不能超过 512 个字符', '请检查填写的内容', '服务暂时不可用', '项目已归档，请先恢复项目',
    '未能读取发送结果', '未能读取发送结果', '未能读取发送结果', '连接中断']) {
    await input.press('Enter')
    await expect(page.locator('.toast-error').last()).toContainText(expected)
    await expect(input).toHaveValue(draft)
    await expect(page.locator('body')).not.toContainText(/HIDDEN_INPUT|\[object Object\]|Failed to fetch|Traceback/)
    await page.locator('.toast-error button').last().click()
    await expect(page.locator('.toast-error')).toHaveCount(0)
  }
  expect(attempts).toHaveLength(8)
  expect(attempts[0]).toBeTruthy()
  expect(new Set(attempts).size).toBe(1)
})

test('a timeout after repeated Enter keeps the draft and never resubmits automatically', async ({ page }) => {
  await page.clock.install()
  await installChat(page)
  let attempts = 0
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/discussion/start', async route => {
    attempts++
    await gate
    await route.abort()
  })
  await openChat(page)
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('超时后仍然保留')
  await input.press('Enter')
  await expect.poll(() => attempts).toBe(1)
  await input.press('Enter')
  await page.clock.fastForward(30_100)
  await expect(input).toHaveValue('超时后仍然保留')
  await expect(page.locator('.toast-error')).toContainText('未能确认发送结果')
  release()
  await page.clock.fastForward(90_000)
  expect(attempts).toBe(1)
})

test('connection setup failing after acceptance recovers progress without a second submission', async ({ page }) => {
  await page.clock.install()
  const { session, snapshot } = await installChat(page)
  let attempts = 0
  await page.route('**/api/discussion/start', route => {
    attempts++
    const question = route.request().postDataJSON().question
    const user = { ...session.messages![0]!, id: 'accepted', content: question, round: 2 }
    session.messages!.push(user)
    session.is_discussing = true
    session.phase = 'proposal'
    snapshot.runs.push({ ...snapshot.runs[0]!, id: 'new-run', round: 2, status: 'running' })
    return route.fulfill({ status: 202, json: { session_id: session.id, run_id: 'new-run', round: 2, user_msg: user } })
  })
  await openChat(page)
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('已经被服务受理')
  await page.evaluate(() => {
    const Saved = window.EventSource
    window.EventSource = class extends Saved {
      constructor(url: string | URL, options?: EventSourceInit) {
        super(url, options)
        window.EventSource = Saved
        throw new Error('HIDDEN_SETUP_ERROR')
      }
    }
  })
  await input.press('Enter')
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeEnabled()
  await expect(input).toHaveValue('')
  await input.fill('属于下一轮的草稿')
  await page.clock.fastForward(1200)
  await expect.poll(() => streams(page)).toBe(2)
  await expect(input).toHaveValue('属于下一轮的草稿')
  await expect(page.locator('body')).not.toContainText(/HIDDEN_SETUP_ERROR|发送失败/)
  expect(attempts).toBe(1)
})

test('heartbeats and background time do not trigger retries, a silent stream recovers and can be stopped', async ({ page }) => {
  await page.clock.install()
  const { session } = await installChat(page, true)
  const cancellations: string[] = []
  await page.route('**/api/discussion/cancel/' + session.id, route => {
    cancellations.push(route.request().postDataJSON().run_id)
    return cancellations.length === 1
      ? route.fulfill({ status: 503, json: { detail: 'Traceback: HIDDEN_INPUT' } })
      : route.fulfill({ json: { message: '停止中' } })
  })
  await openChat(page)
  const stop = page.getByRole('button', { name: '停止生成', exact: true })
  await expect(stop).toBeEnabled()
  const draft = page.getByRole('textbox', { name: '消息', exact: true })
  await draft.fill('不要丢失下一轮草稿')
  await expect(draft).toHaveValue('不要丢失下一轮草稿')
  for (let i = 0; i < 6; i++) {
    await page.clock.fastForward(20_000)
    await event(page, { type: 'heartbeat' })
  }
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { value: true, configurable: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.clock.fastForward(240_000)
  const resumed = page.waitForResponse('**/api/sessions/')
  await page.evaluate(() => {
    Reflect.deleteProperty(document, 'hidden')
    document.dispatchEvent(new Event('visibilitychange'))
  })
  // Restoring visibility also refreshes sidebar titles. Let that HTTP request
  // finish before advancing the clock past the normal network timeout.
  await (await resumed).finished()
  await page.clock.fastForward(60_000)
  expect(await streams(page)).toBe(1)
  await event(page, { type: 'heartbeat', session_id: 'unrelated-session' })
  await page.clock.fastForward(20_200)
  await expect(page.locator('.stream-progress')).toContainText('正在恢复进度')
  await expect(stop).toBeEnabled()
  await page.clock.fastForward(1200)
  await expect.poll(() => streams(page)).toBe(2)
  await expect(draft).toHaveValue('不要丢失下一轮草稿')
  await stop.click()
  await expect(page.locator('.toast-error')).toContainText('服务暂时不可用')
  await expect(page.locator('body')).not.toContainText('HIDDEN_INPUT')
  await expect(stop).toBeEnabled()
  await stop.click()
  await expect(page.getByRole('button', { name: '正在停止' })).toBeDisabled()
  expect(cancellations).toEqual(['performance-session-run-1', 'performance-session-run-1'])
})

test('live errors, saved failures and uncaught rejections hide provider payloads without removing valid answers', async ({ page }) => {
  const { session, snapshot } = await installChat(page, true)
  const logged: string[] = []
  page.on('console', line => logged.push(line.text()))
  const marker = '连接失败。Authorization: Bearer HIDDEN_INPUT'
  await openChat(page)
  await expect(page.getByRole('button', { name: '停止生成' })).toBeVisible()
  const run = snapshot.runs[0]!
  run.error = marker
  run.status = 'failed'
  session.is_discussing = false
  session.phase = 'failed'
  const answer = session.messages!.at(-1)!
  answer.content = '已生成的正文保留。'
  answer.metadata = { ...answer.metadata, status: 'failed', error_code: 'authentication', error: marker }
  await event(page, { type: 'error', session_id: session.id, run_id: run.id, status: 'failed', error: marker })
  await expect(page.locator('.final-answer')).toContainText(answer.content)
  await expect(page.locator('.final-answer')).toContainText('密钥无效')
  await expect(page.locator('.toast-error')).toContainText('本轮未完成')
  await page.evaluate(text => {
    for (let i = 0; i < 2; i++) {
      const rejection = new PromiseRejectionEvent('unhandledrejection', {
        promise: Promise.resolve(), reason: new Error(text), cancelable: true,
      })
      window.dispatchEvent(rejection)
    }
  }, marker)
  await expect(page.locator('.toast-error').filter({ hasText: '操作未完成' })).toHaveCount(1)
  await expect(page.locator('body')).not.toContainText('HIDDEN_INPUT')
  expect(logged.join(' ')).not.toContain('HIDDEN_INPUT')
})
