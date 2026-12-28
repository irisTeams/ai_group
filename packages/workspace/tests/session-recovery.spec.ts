import { expect, test, type Page } from '@playwright/test'
import { installLongConversation, longConversation } from './fixtures/longConversation'

async function disconnect(page: Page, waitMs: number) {
  await page.evaluate(() => {
    const target = window as unknown as { conversationStream: { onerror: () => void } }
    target.conversationStream.onerror()
  })
  await page.clock.fastForward(waitMs)
}

test('a cancelled single turn without an answer restores its own model and blocks a missing one', async ({ page }) => {
  const { session, snapshot } = await installLongConversation(page, 2)
  session.is_discussing = false
  session.phase = 'cancelled'
  session.messages = session.messages!.filter(message => message.type === 'user' || message.round === 1)
  session.message_count = session.messages.length
  const latest = snapshot.runs.at(-1)!
  latest.mode = 'single'
  latest.status = 'cancelled'
  latest.options.model_ids = ['fixture-model-1']
  await page.goto('/')
  await expect(page.getByRole('button', { name: '对话模式：单模型聊天' })).toBeVisible()
  await expect(page.locator('.picker-trigger')).toContainText('研究模型乙')
  latest.options.model_ids = ['removed-model']
  await page.reload()
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('保留我的模型选择')
  const send = page.getByRole('button', { name: '发送消息', exact: true })
  await expect(page.getByText(/上次使用的模型当前不可用/)).toBeVisible()
  await expect(send).toBeDisabled()
  await input.press('Enter')
  await expect(input).toHaveValue('保留我的模型选择')
  await page.locator('.picker-trigger').click()
  await page.locator('.picker-option').filter({ hasText: '研究模型甲' }).click()
  await expect(send).toBeEnabled()
})

test('missing legacy receipts block submission until reload and restore the active run', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  data.snapshot.runs.at(-1)!.options.knowledge_base_ids = []
  await page.route('**/api/research/sessions/performance-session', route =>
    route.fulfill({ status: 503, json: { detail: 'unavailable' } }), { times: 1 })
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('加载会话失败')
  await expect(page.getByRole('textbox', { name: '消息', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: '重新加载会话' }).click()
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeEnabled()
  const path = '**/api/discussion/cancel/performance-session'
  await page.route(path, route => route.fulfill({ json: { message: '停止中' } }))
  const cancelled = page.waitForRequest(path)
  await page.getByRole('button', { name: '停止生成', exact: true }).click()
  expect((await cancelled).postDataJSON().run_id).toBe(data.snapshot.runs.at(-1)!.id)
})

test('a slow terminal refresh cannot switch memory back on after an explicit change', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  data.session.context = { project_id: null, use_memory: true, recall_history: true }
  await page.goto('/')
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeEnabled()
  const match = (url: URL) => url.pathname === '/api/sessions/performance-session'
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  data.session.is_discussing = false
  data.session.phase = data.snapshot.runs.at(-1)!.status = 'done'
  data.session.messages!.at(-1)!.content = '服务器补全的建议'
  await page.route(match, async route => {
    await gate
    await route.fulfill({ json: data.session })
  })
  const context = { ...data.session.context }
  await page.route('**/api/sessions/performance-session/context', route => {
    if (route.request().method() === 'PUT') Object.assign(context, route.request().postDataJSON())
    return route.fulfill({ json: context })
  })
  const refresh = page.waitForRequest(request => match(new URL(request.url())))
  await page.evaluate(() => {
    const { conversationStream } = window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }
    const run = 'performance-session-run-2'
    conversationStream.onmessage(new MessageEvent('message', { lastEventId: run + ':1', data: JSON.stringify({
      session_id: 'performance-session', run_id: run, event_id: run + ':1', sequence: 1, type: 'done', status: 'done',
    }) }))
  })
  await refresh
  const memory = page.getByRole('checkbox', { name: '使用记忆和决策', exact: true })
  await page.locator('.project-context-bar summary').click()
  await memory.uncheck()
  await expect(memory).toBeEnabled()
  await expect(memory).not.toBeChecked()
  release()
  await expect(page.locator('.final-answer').last()).toContainText('服务器补全的建议')
  await expect(memory).not.toBeChecked()
})

test('the chief shown after deselecting and restoring a model is sent with the new round', async ({ page }) => {
  const { session, snapshot } = await installLongConversation(page, 1)
  session.is_discussing = false
  session.phase = 'done'
  session.chief_judge_id = 'fixture-model-1'
  snapshot.runs[0]!.status = 'done'
  await page.route('**/api/discussion/start', route => route.fulfill({ status: 503, json: { detail: '暂停' } }))
  await page.goto('/')
  await page.locator('.picker-trigger').click()
  const second = page.locator('.picker-option').filter({ hasText: '研究模型乙' })
  await expect(page.getByRole('button', { name: '由研究模型乙汇总' })).toHaveAttribute('aria-pressed', 'true')
  await second.click()
  await second.click()
  await expect(page.getByRole('button', { name: '由研究模型甲汇总' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '完成', exact: true }).click()
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('请重新汇总')
  const sent = page.waitForRequest('**/api/discussion/start')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  expect((await sent).postDataJSON().chief_judge_id).toBe('fixture-model-0')
  await expect(input).toHaveValue('请重新汇总')
})

test('long outages keep an accepted discussion locked and cancellable until a terminal snapshot', async ({ page }) => {
  await page.clock.install()
  const data = await installLongConversation(page, 2)
  await page.goto('/')
  const stop = page.getByRole('button', { name: '停止生成', exact: true })
  await expect(stop).toBeEnabled()
  const count = () => page.evaluate(() => (window as unknown as { conversationStreams: unknown[] }).conversationStreams.length)
  const delays = [1000, 2000, 4000, 8000, 16000, 16000, 16000]
  for (const [index, delay] of delays.entries()) {
    await disconnect(page, delay)
    await expect.poll(count).toBe(index + 2)
    await expect(stop).toBeEnabled()
  }
  data.session.is_discussing = false
  data.session.phase = 'done'
  data.session.messages!.at(-1)!.content = '连接恢复后已保存的完整建议'
  data.snapshot.runs.at(-1)!.status = 'done'
  await disconnect(page, 16000)
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible()
  await expect(page.locator('.final-answer').last()).toContainText('连接恢复后已保存的完整建议')
  await page.clock.fastForward(35000)
  expect(await count()).toBe(delays.length + 1)
})

test('failed session switch cannot reuse a previous project or lose a draft on retry', async ({ page }) => {
  const first = await installLongConversation(page, 2)
  const other = longConversation(1, 'other-session')
  first.session.is_discussing = other.session.is_discussing = false
  first.session.context = { project_id: null, use_memory: false, recall_history: false }
  first.snapshot.runs.at(-1)!.options.web_search = true
  const list = [first.session, other.session].map(item => ({ ...item, messages: undefined }))
  await page.route('**/api/sessions/', route => route.fulfill({ json: { items: list } }))
  let fail = false
  await page.route(url => url.pathname === '/api/sessions/other-session', route => fail
    ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } }) : route.fulfill({ json: other.session }))
  await page.route('**/api/research/sessions/other-session', route => route.fulfill({ json: other.snapshot }))
  await page.goto('/')
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  const otherButton = page.locator('[data-session-id="other-session"] .session-open')
  const firstButton = page.locator('[data-session-id="performance-session"] .session-open')
  await otherButton.click()
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  await input.fill('独立会话中尚未发送的内容')
  await firstButton.click()
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toBeChecked()
  fail = true
  await otherButton.click()
  await expect(page.getByRole('alert')).toContainText('加载会话失败')
  await expect(input).toHaveCount(0)
  fail = false
  await page.getByRole('button', { name: '重新加载会话' }).click()
  await expect(input).toHaveValue('独立会话中尚未发送的内容')
  await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).not.toBeChecked()
  await expect(page.locator('.conversation-round')).toHaveCount(1)
})
