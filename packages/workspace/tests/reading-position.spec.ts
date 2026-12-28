import { expect, test, type Locator, type Page } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

async function emit(page: Page, sequence: number, event: Record<string, unknown>) {
  await page.evaluate(({ sequence, event }) => {
    const { conversationStream } = window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }
    const runId = 'performance-session-run-2'
    const id = runId + ':' + sequence
    conversationStream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({
      session_id: 'performance-session', run_id: runId, event_id: id, sequence, ...event,
    }) }))
  }, { sequence, event })
}

function offset(target: Locator) {
  return target.evaluate(node => node.getBoundingClientRect().top - node.closest('.messages-scroll')!.getBoundingClientRect().top)
}

async function openInPlace(control: Locator, keyboard = false) {
  await control.evaluate(node => {
    node.scrollIntoView({ block: 'center', behavior: 'instant' })
    if (node instanceof HTMLElement) node.focus({ preventScroll: true })
  })
  const top = await offset(control)
  if (keyboard) await control.press('Enter')
  else await control.click()
  await expect.poll(async () => Math.abs(await offset(control) - top)).toBeLessThan(2)
  const shifts = await control.evaluate(async (node, start) => {
    const viewport = node.closest('.messages-scroll')!
    const samples = []
    for (let i = 0; i < 4; i++) {
      await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
      samples.push(Math.abs(node.getBoundingClientRect().top - viewport.getBoundingClientRect().top - start))
    }
    return samples
  }, top)
  expect(Math.max(...shifts)).toBeLessThan(2)
}

for (const width of [1366, 390]) {
  test('expanding reviews, long answers and evidence keeps the clicked control in view at ' + width, async ({ page }) => {
    const { session, snapshot } = await installLongConversation(page, 3)
    session.is_discussing = false
    session.phase = 'done'
    const run = snapshot.runs.at(-1)!
    run.status = 'done'
    run.options.web_search = true
    const proposal = session.messages!.find(item => item.id.endsWith('3-proposal-a'))!
    const review = session.messages!.find(item => item.id.endsWith('3-review-b'))!
    proposal.content = proposal.content.repeat(7)
    proposal.metadata!.discussion = { kind: 'proposal', claims: [{ id: 'C1', kind: 'claim', text: '比较两种安排' }] }
    review.metadata!.discussion = { kind: 'review', challenges: [{ claim_id: 'C1', proposal_message_id: proposal.id,
      author_id: proposal.model_id!, text: '核对每周可用时间和预算。'.repeat(25) }] }
    snapshot.searches.push({ id: 'query', run_id: run.id, model_id: 'fixture-model-0', phase: 'proposal',
      query: '课程学费', provider: 'exa', status: 'complete', result_count: 8, created_at: run.created_at })
    for (let i = 0; i < 8; i++) snapshot.sources.push({
      id: 'W' + String(i).padStart(12, '0'), run_id: run.id, search_id: 'query', model_id: 'fixture-model-0', kind: 'web',
      title: '收费细则' + i, url: 'https://example.org/course', locator: {}, excerpt: '按学期收取。'.repeat(18), retrieved_at: run.created_at,
    })
    session.messages!.at(-1)!.metadata!.citation_ids = snapshot.sources.map(source => source.id)
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/')
    const round = page.locator('[data-round="3"]')
    await expect(round.locator('.process-toggle')).toBeVisible()
    await page.evaluate(() => document.fonts.ready)
    await openInPlace(round.locator('.process-toggle'))
    const expand = round.locator('.expand-proposal')
    await openInPlace(expand, true)
    await expect(round.locator('.proposal-body.expanded')).toBeVisible()
    const collapse = round.locator('.collapse-proposal')
    await collapse.focus()
    await collapse.press('Enter')
    await expect(expand).toBeFocused()
    await expect(expand).toBeInViewport()
    await openInPlace(round.locator('.debate-entry summary').first(), true)
    await expect(round.locator('.debate-content').first()).toBeVisible()
    await openInPlace(round.locator('.threads-trigger'))
    await expect(round.locator('.thread-list')).toBeVisible()
    const citations = round.locator('.final-answer .sources-trigger')
    await openInPlace(citations)
    await expect(round.locator('.final-answer .source-rows li')).toHaveCount(8)
    await citations.click()
    await openInPlace(round.locator('.research-details summary'))
    await openInPlace(round.locator('.research-details .sources-trigger'))
    await expect(round.locator('.research-details .source-rows li')).toHaveCount(8)
  })
}

async function startReading(page: Page, target: Locator) {
  await page.evaluate(() => document.fonts.ready.then(() => true))
  await target.evaluate(node => {
    const scroll = node.closest('.messages-scroll')!
    scroll.scrollTop += node.getBoundingClientRect().top - scroll.getBoundingClientRect().top - 12
  })
  await expect(page.getByRole('button', { name: '回到最新消息' })).toBeVisible()
  await expect.poll(async () => Math.abs(await offset(target) - 12)).toBeLessThan(2)
}

async function finish(page: Page, data: Awaited<ReturnType<typeof installLongConversation>>) {
  data.session.is_discussing = false
  data.session.phase = 'done'
  const run = data.snapshot.runs.at(-1)!
  run.status = 'done'
  // This extra notice arrives in the persisted snapshot after the terminal event.
  run.stats.deliberation = { unanswered_claim_ids: ['P1-C1'], budget_skipped_claim_ids: [],
    response_models_attempted: [], response_model_limit: 1 }
  await emit(page, 2, { type: 'done', status: 'done' })
  await expect(page.locator('[data-round="2"] .run-notice')).toContainText('仍有 1 项质疑待跟进')
}

test('reading an active review survives aggregation, completion and the subsequent snapshot', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  data.session.phase = 'debate'
  data.session.messages!.at(-1)!.content = data.markdown.repeat(5)
  await page.goto('/')
  const round = page.locator('[data-round="2"]')
  const review = round.locator('.debate-entry').first()
  await expect(review.locator('.debate-content')).toContainText('本轮标识 2-review-a')
  await startReading(page, review)
  await emit(page, 1, { type: 'phase', phase: 'aggregation' })
  await expect(page.locator('.activity-status')).toContainText('汇总建议')
  await expect(review.locator('.debate-content')).toBeVisible()
  await expect.poll(async () => Math.abs(await offset(review) - 12)).toBeLessThan(2)
  await finish(page, data)
  await expect(review.locator('.debate-content')).toBeVisible()
  await expect.poll(async () => Math.abs(await offset(review) - 12)).toBeLessThan(2)
  expect(await offset(round.locator('.final-answer'))).toBeGreaterThan(await offset(review))
  await round.getByRole('button', { name: /收起讨论过程/ }).click()
  await expect(review).toHaveCount(0)
  await page.reload()
  await expect(round.getByRole('button', { name: /查看讨论过程/ })).toBeVisible()
  expect(await offset(round.locator('.final-answer'))).toBeLessThan(await offset(round.locator('.process-bar')))
})

test('mobile readers keep their expanded web sources in place when an answer finishes', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  const run = data.snapshot.runs.at(-1)!
  run.options.web_search = true
  data.snapshot.searches.push({ id: 'query', run_id: run.id, model_id: 'fixture-model-0', phase: 'proposal',
    query: '学费', provider: 'exa', status: 'complete', result_count: 1, created_at: run.created_at })
  data.snapshot.sources.push({ id: 'W000000000001', run_id: run.id, search_id: 'query', model_id: 'fixture-model-0',
    kind: 'web', title: '课程收费说明', url: 'https://example.org/course', excerpt: '按学期收取。', locator: {}, retrieved_at: run.created_at })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.keyboard.press('Escape')
  const research = page.locator('[data-round="2"] .research-details')
  await research.locator('summary').click()
  await research.getByRole('button', { name: /条检索资料/ }).click()
  const source = research.getByRole('link', { name: /课程收费说明/ })
  await expect(source).toBeVisible()
  await startReading(page, research)
  await finish(page, data)
  await expect(source).toBeVisible()
  await expect.poll(async () => Math.abs(await offset(research) - 12)).toBeLessThan(2)
})

test('a follow-up in a long conversation is already aligned on its first frame', async ({ page }) => {
  const { session, snapshot } = await installLongConversation(page, 20)
  session.phase = 'done'
  session.is_discussing = false
  snapshot.runs.at(-1)!.status = 'done'
  const question = '最终确认的预算和上课时间是什么？'
  await page.route('**/api/discussion/start', route => route.fulfill({ status: 202, json: {
    session_id: session.id, run_id: 'follow-up', round: 21,
    user_msg: { id: 'follow-up-question', type: 'user', session_id: session.id, round: 21, phase: 'idle',
      content: question, created_at: new Date().toISOString() },
  } }))
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(20)
  await page.getByLabel('消息', { exact: true }).fill(question)
  await expect.poll(() => page.locator('.messages-scroll').evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(2)
  // Register before sending. Waiting for a visible bubble would miss a single offscreen frame.
  const samples = page.evaluate(() => new Promise<number[]>(resolve => {
    const positions: number[] = []
    const start = performance.now()
    function sample() {
      const bubble = document.querySelector('[data-round="21"] .user-bubble')
      if (bubble) positions.push(bubble.getBoundingClientRect().top)
      if (positions.length === 8 || performance.now() - start > 5000) resolve(positions)
      else requestAnimationFrame(sample)
    }
    requestAnimationFrame(sample)
  }))
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  const tops = await samples
  expect(tops).toHaveLength(8)
  expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(2)
  await expect(page.locator('[data-round="21"] .user-bubble')).toBeInViewport({ ratio: 1 })
})

test('following the live answer still opens a long recommendation at its heading', async ({ page }) => {
  const data = await installLongConversation(page, 2)
  data.session.messages!.at(-1)!.content = data.markdown.repeat(5)
  await page.goto('/')
  const round = page.locator('[data-round="2"]')
  await expect(round.locator('.final-answer')).toBeVisible()
  await expect.poll(() => page.locator('.messages-scroll').evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(2)
  await finish(page, data)
  await expect(round.locator('.proposal-workbench')).toHaveCount(0)
  await expect.poll(async () => Math.abs(await offset(round.locator('.final-answer')) - 16)).toBeLessThan(2)
})

test('scrolling up a long recommendation keeps the same paragraphs in view as more blocks are laid out', async ({ page }) => {
  const data = await installLongConversation(page, 15)
  const paragraphs = Array.from({ length: 180 }, (_, index) =>
    '第 ' + (index + 1) + ' 点。' + '分步骤核对费用、时间和课后练习。'.repeat(index % 9 + 1))
  data.session.messages!.at(-1)!.content = paragraphs.join('\n\n')
  await page.goto('/')
  const scroll = page.locator('.messages-scroll')
  await expect(page.locator('.final-answer').last()).toContainText('第 180 点')
  await page.evaluate(() => document.fonts.ready)
  await expect.poll(() => scroll.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThan(2)
  const samples = await scroll.evaluate(async element => {
    const frame = () => new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
    const samples = []
    await frame()
    await frame()
    for (let i = 0; i < 80; i++) {
      const rect = element.getBoundingClientRect()
      const marker = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2)?.closest('p')
      const start = marker?.getBoundingClientRect().top
      element.scrollTop -= 55
      await frame()
      await frame()
      if (marker && start !== undefined) samples.push(marker.getBoundingClientRect().top - start)
    }
    return samples
  })
  expect(samples.length).toBeGreaterThan(30)
  expect(Math.max(...samples.map(value => Math.abs(value - 55)))).toBeLessThan(3)
  await page.getByRole('button', { name: '回到最新消息' }).click()
  await expect.poll(() => scroll.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThan(2)
})
