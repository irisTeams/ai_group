import { expect, test, type Page } from '@playwright/test'
import type { Message } from '../src/types'
import { installLongConversation, longConversation } from './fixtures/longConversation'

async function emit(page: Page, events: Record<string, unknown>[]) {
  await page.evaluate(events => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    for (const event of events) {
      const id = `performance-session-run-2:${event.sequence}`
      stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({
        session_id: 'performance-session', run_id: 'performance-session-run-2', event_id: id, ...event,
      }) }))
    }
  }, events)
}
const answer = 'performance-session-2-answer'
const urls = (page: Page) => page.evaluate(() => (window as unknown as { conversationStreams: { url: string }[] }).conversationStreams.map(stream => stream.url))

test('plain batches retain reactive rows and interleaved metadata survives until the frame commits', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  const proposal = 'performance-session-2-proposal-a'
  for (const message of data.session.messages!) {
    if (message.id === answer || message.id === proposal) message.metadata!.status = 'streaming'
  }
  await page.goto('/')
  const round = page.locator('.conversation-round').last()
  const body = round.locator('.final-answer .markdown-body')
  await expect(body).toContainText('本轮标识 2-answer。')
  const saved = await page.evaluateHandle(async () => {
    const path = '/src/composables/useDiscussionStream.ts'
    const rows = (await import(path)).useDiscussionStream().messages.value as Message[]
    return rows.map(message => ({ message, metadata: message.metadata }))
  })
  await emit(page, [
    { type: 'chunk', sequence: 1, msg_id: answer, content: '本轮建议' },
    { type: 'chunk', sequence: 2, msg_id: proposal, content: '独立意见' },
    { type: 'delta', sequence: 3, msg_id: answer, base_sequence: 1, delta: '一' },
  ])
  await expect(body).toHaveText('本轮建议一')
  await emit(page, [
    { type: 'delta', sequence: 4, msg_id: proposal, base_sequence: 2, delta: '二' },
    { type: 'delta', sequence: 5, msg_id: answer, base_sequence: 3, delta: '。' },
  ])
  await expect(body).toHaveText('本轮建议一。')
  await expect(round.locator('.proposal-body')).toHaveText('独立意见二')
  expect(await saved.evaluate(async before => {
    const path = '/src/composables/useDiscussionStream.ts'
    const rows = (await import(path)).useDiscussionStream().messages.value as Message[]
    return before.every(({ message, metadata }, i) => rows[i] === message && message.metadata === metadata)
  })).toBe(true)
  await saved.dispose()
  await emit(page, [
    { type: 'delta', sequence: 6, msg_id: answer, base_sequence: 5, delta: '补' },
    { type: 'delta', sequence: 7, msg_id: answer, base_sequence: 6, delta: '充', reply_to: proposal,
      metadata: { status: 'streaming', context: { compressed_history_messages: 3 } } },
    { type: 'delta', sequence: 8, msg_id: answer, base_sequence: 7, delta: '。' },
  ])
  await expect(body).toHaveText('本轮建议一。补充。')
  const row = await page.evaluate(async id => {
    const path = '/src/composables/useDiscussionStream.ts'
    const rows = (await import(path)).useDiscussionStream().messages.value as Message[]
    return rows.find(item => item.id === id)
  }, answer)
  expect(row).toMatchObject({ reply_to: proposal, metadata: { status: 'streaming', context: { compressed_history_messages: 3 } } })
  await emit(page, [
    { type: 'delta', sequence: 9, msg_id: answer, base_sequence: 8, delta: '保留结尾' },
    { type: 'error', sequence: 10, msg_id: answer, model_id: 'fixture-model-0', phase: 'aggregation', round: 2,
      error: '连接中断', metadata: { status: 'failed' } },
  ])
  await expect(body).toHaveText('本轮建议一。补充。保留结尾')
  await expect(round.locator('.final-answer .message-status')).toHaveAttribute('data-status', 'failed')
})

for (const status of ['complete', 'failed', 'cancelled']) {
  test('streamed code stays escaped and highlights cached blocks on ' + status, async ({ page }) => {
    const data = await installLongConversation(page, 2)
    const message = data.session.messages!.at(-1)!
    message.metadata!.status = 'streaming'
    message.content = '生成中'
    await page.goto('/')
    const body = page.locator('.final-answer .markdown-body').last()
    await expect(body).toHaveText('生成中')
    const first = 'const label = "<img src=x onerror=alert(1)> & <script>";'
    const content = '~~~javascript\n' + first + '\n~~~\n\n' + '多段正文。'.repeat(18).concat('\n\n').repeat(16)
      + '[查阅资料](https://example.org/guide)\n\n~~~javascript\nconst total = 1'
    const tail = ' + 2;\n~~~'
    await emit(page, [{ type: 'chunk', sequence: 1, msg_id: answer, content }])
    await expect(body.locator('.markdown-section')).toHaveCount(2)
    const code = body.locator('code.hljs')
    await expect(code).toHaveText([first, 'const total = 1'])
    await expect(body.locator('code span, img, script, a')).toHaveCount(0)
    await emit(page, [{ type: 'delta', sequence: 2, msg_id: answer, base_sequence: 1, delta: tail }])
    await expect(code.last()).toHaveText('const total = 1 + 2;')
    await expect(body.locator('code span')).toHaveCount(0)
    if (status === 'complete') {
      await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {
        value: { writeText: async (value: string) => { Object.assign(window, { copiedCode: value }) } },
      }))
      await body.locator('.hljs-copy-btn').first().click()
      expect(await page.evaluate(() => (window as unknown as { copiedCode: string }).copiedCode)).toBe(first)
    }
    await emit(page, [{
      type: status === 'failed' ? 'error' : 'complete', sequence: 3, msg_id: answer,
      model_id: message.model_id, phase: message.phase, round: message.round,
      content: content + tail, metadata: { status },
    }])
    await expect(body.locator('code .hljs-keyword')).toHaveText(['const', 'const'])
    await expect(code).toHaveText([first, 'const total = 1 + 2;'])
    await expect(body.locator('img, script, [onerror]')).toHaveCount(0)
    await expect(body.locator('a')).toHaveCount(status === 'complete' ? 1 : 0)
  })
}

test('interleaved deltas, replay duplicates and completion keep exact Unicode text', async ({ page }) => {
  await installLongConversation(page, 2)
  await page.goto('/')
  const last = page.locator('.conversation-round').last()
  await expect(last).toContainText('本轮标识 2-answer。')
  const proposal = 'performance-session-2-proposal-a'
  const events: Record<string, unknown>[] = [
    { type: 'chunk', sequence: 1, msg_id: answer, content: '甲😀' },
    { type: 'chunk', sequence: 2, msg_id: proposal, content: '乙' },
  ]
  let answerBase = 1, proposalBase = 2
  for (let sequence = 3; sequence < 83; sequence += 2) {
    events.push({ type: 'delta', sequence, msg_id: answer, base_sequence: answerBase, delta: '中文😀e\u0301' })
    events.push({ type: 'delta', sequence: sequence + 1, msg_id: proposal, base_sequence: proposalBase, delta: '独立' })
    answerBase = sequence; proposalBase = sequence + 1
  }
  await emit(page, events)
  await expect(last.locator('.final-answer .markdown-body')).toHaveText('甲😀' + '中文😀e\u0301'.repeat(40))
  await expect(last.locator('.proposal-body')).toHaveText('乙' + '独立'.repeat(40))
  await emit(page, [events[2]!, events[events.length - 2]!,
    { type: 'delta', sequence: 900, msg_id: answer, base_sequence: 'bad', delta: '非法' },
    { type: 'delta', sequence: 900, msg_id: answer, base_sequence: answerBase, delta: 123 },
    { type: 'delta', sequence: 900, msg_id: answer, base_sequence: answerBase, delta: '串轮', run_id: 'foreign' },
  ])
  await expect(last.locator('.final-answer .markdown-body')).toHaveText('甲😀' + '中文😀e\u0301'.repeat(40))
  expect(await urls(page)).toHaveLength(1)
  await emit(page, [
    { type: 'delta', sequence: 83, msg_id: answer, base_sequence: answerBase, delta: '尚未绘制的尾部' },
    { type: 'complete', sequence: 84, msg_id: answer, model_id: 'fixture-model-0', phase: 'aggregation', round: 2,
      content: '最终修订😀', metadata: { status: 'complete' } },
  ])
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  await expect(last.locator('.final-answer .markdown-body')).toHaveText('最终修订😀')
})

test('reconnect preserves a cursor base and switching sessions discards pending or late text', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  const message = data.session.messages!.find(item => item.id === answer)!
  message.content = ''; message.metadata!.status = 'streaming'
  const other = longConversation(1, 'other-session')
  await page.route('**/api/sessions/', route => route.fulfill({ json: { items: [data.session, other.session].map(item => ({ ...item, messages: undefined })) } }))
  await page.route(url => url.pathname === '/api/sessions/other-session', route => route.fulfill({ json: other.session }))
  await page.route('**/api/research/sessions/other-session', route => route.fulfill({ json: other.snapshot }))
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await emit(page, [{ type: 'chunk', sequence: 1, msg_id: answer, content: '重连之前😀' },
    { type: 'delta', sequence: 2, msg_id: answer, base_sequence: 1, delta: '已收到' }])
  await expect(page.locator('.final-answer').last()).toContainText('重连之前😀已收到')
  await page.evaluate(() => (window as unknown as { conversationStream: { onerror: () => void } }).conversationStream.onerror())
  await expect.poll(async () => (await urls(page)).length).toBe(2)
  const resumed = new URL((await urls(page))[1]!, 'http://localhost')
  expect(resumed.searchParams.get('protocol')).toBe('2')
  expect(resumed.searchParams.get('after')).toBe('performance-session-run-2:2')
  await expect(page.locator('.final-answer').last()).toContainText('重连之前😀已收到')
  await emit(page, [{ type: 'delta', sequence: 3, msg_id: answer, base_sequence: 2, delta: '继续后半段' }])
  await expect(page.locator('.final-answer').last()).toContainText('重连之前😀已收到继续后半段')
  await page.evaluate(async () => {
    const path = '/src/composables/useDiscussionStream.ts'
    const stream = (await import(path)).useDiscussionStream()
    const target = window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }
    const previous = target.conversationStream
    const sendLate = () => previous.onmessage(new MessageEvent('message', { lastEventId: 'performance-session-run-2:4', data: JSON.stringify({
      type: 'delta', sequence: 4, event_id: 'performance-session-run-2:4', session_id: 'performance-session', run_id: 'performance-session-run-2',
      msg_id: 'performance-session-2-answer', base_sequence: 3, delta: '禁止串会话',
    }) }))
    sendLate()
    await stream.switchSession('other-session')
    sendLate()
  })
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  await expect(page.locator('.message-list')).not.toContainText('禁止串会话')
  await page.locator('[data-session-id="performance-session"] .session-open').click()
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  expect(new URL((await urls(page)).at(-1)!, 'http://localhost').searchParams.has('after')).toBe(false)
})

test('a missing predecessor resyncs and hidden-frame fallback still displays received text', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  const message = data.session.messages!.find(item => item.id === answer)!
  message.content = ''; message.metadata!.status = 'streaming'
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await emit(page, [{ type: 'delta', sequence: 3, msg_id: answer, base_sequence: 2, delta: '缺失前文不能拼接' }])
  await expect.poll(async () => (await urls(page)).length).toBe(2)
  expect(new URL((await urls(page))[1]!, 'http://localhost').searchParams.has('after')).toBe(false)
  await expect(page.locator('.final-answer').last()).not.toContainText('缺失前文不能拼接')
  await page.evaluate(() => {
    Object.assign(window, { restoreAnimationFrame: window.requestAnimationFrame })
    window.requestAnimationFrame = () => 0x7fffffff
  })
  await emit(page, [{ type: 'chunk', sequence: 1, msg_id: answer, content: '恢复后的前文' },
    { type: 'delta', sequence: 2, msg_id: answer, base_sequence: 1, delta: '与后台标签页尾部😀' }])
  await expect(page.locator('.final-answer').last()).toContainText('恢复后的前文与后台标签页尾部😀')
  await page.evaluate(() => { window.requestAnimationFrame = (window as unknown as { restoreAnimationFrame: typeof requestAnimationFrame }).restoreAnimationFrame })
})
