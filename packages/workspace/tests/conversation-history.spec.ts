import { expect, test, type Page } from '@playwright/test'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import fs from 'node:fs/promises'
import { installLongConversation, longConversation } from './fixtures/longConversation'

test('older rounds load without moving the reading anchor and closed reviews mount on demand', async ({ page }) => {
  const data = await installLongConversation(page, 45)
  const review = data.session.messages!.find(message => message.id === 'performance-session-26-review-a')!
  review.content += '\n\n历史引用 [来源 1]'
  review.metadata!.citation_ids = ['W123456789abc']
  data.snapshot.sources.push({ id: 'W123456789abc', run_id: review.metadata!.run_id!, kind: 'web',
    model_id: 'fixture-model-0', title: '历史资料验证', url: 'https://example.com/history',
    excerpt: '这是一条用于历史引用测试的模拟资料。', retrieved_at: '2026-01-01T00:00:00Z', locator: {} })
  await page.goto('/')
  const rounds = page.locator('.conversation-round')
  const scroll = page.locator('.messages-scroll')
  await expect(rounds).toHaveCount(20)
  await expect(rounds.first()).toHaveAttribute('data-round', '26')
  await expect.poll(() => scroll.evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeLessThan(2)
  await expect(page.locator('.debate-content')).toHaveCount(0)
  await page.getByLabel('消息', { exact: true }).fill('尚未发送的下一轮问题')
  await scroll.evaluate(element => { element.scrollTop = 0 })
  const anchor = page.locator('[data-round="26"]')
  // Lazy history rows can change the scrollable height while the same text
  // stays in place. Measure the visible round relative to the reading area.
  const readingOffset = () => anchor.evaluate(node =>
    node.getBoundingClientRect().top - node.closest('.messages-scroll')!.getBoundingClientRect().top)
  const anchorTop = await readingOffset()
  await page.getByRole('button', { name: /查看更早的对话/ }).click()
  await expect(rounds).toHaveCount(40)
  await expect.poll(async () => Math.abs(await readingOffset() - anchorTop)).toBeLessThan(2)
  await page.evaluate(() => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    for (let sequence = 1; sequence <= 5; sequence++) {
      const id = `performance-session-run-45:${sequence}`
      stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({ type: 'chunk',
        session_id: 'performance-session', run_id: 'performance-session-run-45', sequence, event_id: id,
        msg_id: 'performance-session-45-answer', content: '最新回答继续增长。\n\n'.repeat(sequence * 100) }) }))
    }
  })
  // Offscreen Markdown retains its last layout while the stream keeps the latest text.
  // It must catch up when the user returns, without shifting the history being read.
  await page.waitForTimeout(150)
  expect(Math.abs(await readingOffset() - anchorTop)).toBeLessThan(2)
  await expect(page.getByLabel('消息', { exact: true })).toHaveValue('尚未发送的下一轮问题')
  await expect(anchor.locator('.proposal-workbench')).toHaveCount(0)
  await anchor.getByRole('button', { name: /查看讨论过程/ }).click()
  const reviewEntry = anchor.locator('.debate-entry').first()
  await reviewEntry.locator('summary').focus()
  await page.keyboard.press('Enter')
  await expect(reviewEntry.locator('.debate-content')).toContainText('本轮标识 26-review-a。')
  await reviewEntry.getByRole('link', { name: '来源 1，预览' }).click()
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toContainText('历史资料验证')
  await page.keyboard.press('Escape')
  const emitPhase = (phase: string, sequence: number) => page.evaluate(({ phase, sequence }) => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    const id = `performance-session-run-45:${sequence}`
    stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({ type: 'phase', phase,
      session_id: 'performance-session', run_id: 'performance-session-run-45', sequence, event_id: id }) }))
  }, { phase, sequence })
  await emitPhase('debate', 6)
  await expect(rounds.last().locator('.debate-content')).toHaveCount(2)
  await expect(reviewEntry.locator('.debate-content')).toBeVisible()
  await expect(page.locator('.debate-content')).toHaveCount(3)
  await emitPhase('aggregation', 7)
  await expect(rounds.last().locator('.debate-content')).toHaveCount(0)
  await reviewEntry.locator('summary').click()
  await expect(reviewEntry.locator('.debate-content')).toHaveCount(0)
  await scroll.evaluate(element => { element.scrollTop = 0 })
  await page.getByRole('button', { name: /查看更早的对话/ }).focus()
  await page.keyboard.press('Enter')
  await expect(rounds).toHaveCount(45)
  await expect(rounds.first()).toHaveAttribute('data-round', '1')
  await expect(page.getByRole('button', { name: /查看更早的对话/ })).toHaveCount(0)
  await page.getByRole('button', { name: '回到最新消息', exact: true }).click()
  await expect(rounds.last()).toContainText('最新回答继续增长。')
  await expect.poll(() => scroll.evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeLessThan(2)
  await page.evaluate(() => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    const id = 'performance-session-run-45:8'
    stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({ type: 'chunk',
      session_id: 'performance-session', run_id: 'performance-session-run-45', sequence: 8, event_id: id,
      msg_id: 'performance-session-45-answer', content: '固定到底部后继续跟随。\n\n'.repeat(600) }) }))
  })
  await expect(rounds.last()).toContainText('固定到底部后继续跟随。')
  await expect.poll(() => scroll.evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight)).toBeLessThan(2)
})

async function installTwoHistories(page: Page) {
  const data = await installLongConversation(page, 45)
  const other = longConversation(2, 'other-session')
  await page.route('**/api/sessions/', route => route.fulfill({ json: { items: [data.session, other.session].map(item => ({ ...item, messages: undefined })) } }))
  await page.route(url => url.pathname === '/api/sessions/other-session', route => route.fulfill({ json: other.session }))
  await page.route('**/api/research/sessions/other-session', route => route.fulfill({ json: other.snapshot }))
}

test('history batches reset per conversation and fit the narrow layout', async ({ page }) => {
  await installTwoHistories(page)
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(20)
  await page.locator('.messages-scroll').evaluate(element => { element.scrollTop = 0 })
  const directory = logPath('conversation-performance')
  await fs.mkdir(directory, { recursive: true })
  await page.screenshot({ path: path.join(directory, 'history-1366.png'), animations: 'disabled' })
  await page.getByRole('button', { name: /查看更早的对话/ }).click()
  await expect(page.locator('.conversation-round')).toHaveCount(40)
  await page.locator('[data-session-id="other-session"] .session-open').click()
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await expect(page.getByRole('button', { name: /查看更早的对话/ })).toHaveCount(0)
  await page.locator('[data-session-id="performance-session"] .session-open').click()
  await expect(page.locator('.conversation-round')).toHaveCount(20)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true }).click()
  await expect.poll(() => page.locator('.sidebar').evaluate(element => element.getBoundingClientRect().right)).toBeLessThanOrEqual(0)
  await page.locator('.messages-scroll').evaluate(element => { element.scrollTop = 0 })
  await expect(page.getByRole('button', { name: /查看更早的对话/ })).toBeInViewport()
  expect(await page.locator('.messages-scroll').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0)
  await page.screenshot({ path: path.join(directory, 'history-390.png'), animations: 'disabled' })
  await page.getByRole('button', { name: /查看更早的对话/ }).click()
  await expect(page.locator('.conversation-round')).toHaveCount(40)
})

for (const readEarlier of [false, true]) {
  test(`a long history can open while the reader ${readEarlier ? 'scrolls up immediately' : 'stays at the newest answer'}`, async ({ page }) => {
    await installLongConversation(page, 45)
    await page.addInitScript(scrollUp => {
      const observations = { firstBatch: 0, atBottom: [] as number[], reading: [] as number[], finished: false }
      Object.assign(window, { openingHistory: observations })
      let moved = false
      const observer = new MutationObserver(() => {
        const scroller = document.querySelector<HTMLElement>('.messages-scroll')
        const answer = scroller?.querySelector<HTMLElement>('[data-round="45"] .final-answer')
        if (!scroller || !answer) return
        observer.disconnect()
        observations.firstBatch = scroller.querySelectorAll('.conversation-round').length
        // ResizeObserver samples the rendered layout before paint. Keep the
        // same answer as anchor while preceding DOM nodes are inserted.
        const display = new ResizeObserver(() => {
          if (!moved) observations.atBottom.push(scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop)
          if (scrollUp && !moved) {
            scroller.scrollTop = Math.max(0, scroller.scrollTop - 160)
            moved = true
          }
          if (moved) observations.reading.push(answer.getBoundingClientRect().bottom)
          if (scroller.querySelectorAll('.conversation-round').length === 20) {
            observations.finished = true
            display.disconnect()
          }
        })
        display.observe(scroller.querySelector('.conversation-content')!)
      })
      observer.observe(document, { childList: true, subtree: true })
    }, readEarlier)
    await page.goto('/')
    const result = () => page.evaluate(() => (window as unknown as { openingHistory: {
      firstBatch: number; atBottom: number[]; reading: number[]; finished: boolean
    } }).openingHistory)
    await expect.poll(async () => (await result()).finished).toBe(true)
    const { firstBatch, atBottom, reading } = await result()
    expect(firstBatch).toBeGreaterThan(0)
    expect(firstBatch).toBeLessThan(20)
    expect(Math.max(...atBottom.map(Math.abs))).toBeLessThan(2)
    if (readEarlier) {
      expect(reading.length).toBeGreaterThan(1)
      expect(Math.max(...reading) - Math.min(...reading)).toBeLessThan(2)
    }
    await expect(page.locator('[data-round="45"] .round-rule')).toHaveText('第 45 轮')
    await expect(page.locator('.conversation-round').first()).toHaveAttribute('data-round', '26')
  })
}

test('switching immediately discards unfinished rendering from the previous session', async ({ page }) => {
  await installTwoHistories(page)
  await page.addInitScript(() => {
    const observer = new MutationObserver(() => {
      const next = document.querySelector<HTMLButtonElement>('[data-session-id="other-session"] .session-open')
      if (!next || !document.querySelector('[data-round="45"] .final-answer')) return
      observer.disconnect()
      requestAnimationFrame(() => {
        Object.assign(window, { previousRoundCount: document.querySelectorAll('.conversation-round').length })
        next.click()
      })
    })
    observer.observe(document, { childList: true, subtree: true })
  })
  await page.goto('/')
  await expect(page.locator('[data-round="2"] .final-answer')).toContainText('本轮标识 2-answer。')
  expect(await page.evaluate(() => Reflect.get(window, 'previousRoundCount'))).toBeLessThan(20)
  await expect(page.locator('.conversation-round')).toHaveCount(2)
  await page.locator('[data-session-id="performance-session"] .session-open').click()
  await expect(page.locator('.conversation-round')).toHaveCount(20)
  await expect(page.locator('.conversation-round').last()).toHaveAttribute('data-round', '45')
})
