import { expect, test } from '@playwright/test'

test('malformed, foreign and replayed stream events cannot change the current conversation', async ({ page }) => {
  await page.addInitScript(() => {
    const streams: { onmessage: ((event: MessageEvent) => void) | null }[] = []
    class FakeEventSource {
      onmessage: ((event: MessageEvent) => void) | null = null
      onopen = null
      onerror = null
      constructor(_url: string) { streams.push(this) }
      close() {}
    }
    window.EventSource = FakeEventSource as unknown as typeof EventSource
    Object.assign(window, { emitFixtureEvent: (data: string, id = '') => {
      streams.at(-1)?.onmessage?.(new MessageEvent('message', { data, lastEventId: id }))
    } })
  })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: 'http://127.0.0.1:18003' + url.pathname + url.search })
  })
  await page.goto('/')
  await page.locator('.app-shell').waitFor()
  await page.evaluate(async () => {
    const modules = ['/src/composables/useDiscussionStream.ts', '/src/composables/useResearch.ts', '/src/composables/useSessions.ts']
    const [streamModule, researchModule, sessionsModule] = await Promise.all(modules.map(path => import(path)))
    const stream = streamModule.useDiscussionStream()
    const research = researchModule.useResearch()
    sessionsModule.useSessions().activeSessionId.value = 'contract-session'
    research.resetResearch()
    research.recordRun('current-run', 2, 'discussion', true)
    stream.messages.value = []
    stream.phase.value = 'proposal'
    stream.connectStream('contract-session')
    Object.assign(window, { contractState: () => ({ phase: stream.phase.value,
      messages: stream.messages.value.map((item: { content: string }) => item.content),
      sourceCount: research.sources.value.length, searches: research.searches.value.length }) })
  })
  const emit = async (event: object | string, sequence?: number) => page.evaluate(({ event, sequence }) => {
    const target = window as unknown as { emitFixtureEvent: (data: string, id?: string) => void }
    const envelope = { session_id: 'contract-session', run_id: 'current-run', sequence,
      event_id: sequence ? `current-run:${sequence}` : undefined }
    target.emitFixtureEvent(typeof event === 'string' ? event : JSON.stringify({ ...envelope, ...event }), sequence ? `current-run:${sequence}` : '')
  }, { event, sequence })
  const state = () => page.evaluate(() => (window as unknown as { contractState: () => object }).contractState())
  const emptyState = { phase: 'proposal', messages: [], sourceCount: 0, searches: 0 }
  for (const event of [
    '{broken', null, [], { type: 'phase', phase: 'unknown-phase' },
    { type: 'complete', content: 'missing identity' },
    { type: 'complete', msg_id: 'broken', model_id: 'fixture-one', phase: 'proposal', round: 2, content: 123 },
    { type: 'phase', phase: 'done', run_id: 'old-run' },
    { type: 'phase', phase: 'done', session_id: 'another-session' },
    { type: 'sources', sources: [{ id: 'broken' }] },
    { type: 'search', search: { id: 'broken' } },
    { type: 'unrecognized', msg_id: 'injected', content: 'not a message' },
  ]) {
    await emit(event === null || Array.isArray(event) ? JSON.stringify(event) : event, 999)
    expect(await state()).toEqual(emptyState)
  }
  // Complete must recover a real message even when start was missed.
  const complete = { type: 'complete', msg_id: 'valid', model_id: 'fixture-one', phase: 'proposal', round: 2, content: 'saved answer' }
  await emit(complete, 2)
  expect(await state()).toEqual({ ...emptyState, messages: ['saved answer'] })
  await emit({ ...complete, content: 'stale answer' }, 1)
  await emit({ ...complete, content: 'duplicate answer' }, 2)
  expect(await state()).toEqual({ ...emptyState, messages: ['saved answer'] })

  const usage = (calls: number) => ({ revision: calls * 3, model_calls: calls, search_calls: 0,
    reported_input_tokens: calls * 10, reported_output_tokens: calls * 5, unreported_model_calls: 0,
    accounted_tokens: calls * 15, running_calls: 0, blocked_calls: 0, overrun_tokens: 0,
    limits: { max_model_calls: 40, max_search_calls: 12, max_total_tokens: 200000, max_output_tokens: 4096, max_response_models: 3 },
    calls: Array.from({ length: calls }, (_, index) => ({ id: `usage-${index}`, model_id: 'fixture-model-0', kind: 'model',
      phase: 'proposal', status: 'complete', input_tokens: 10, output_tokens: 5, reserved_tokens: 0, elapsed_ms: 100, reason: null })) })
  await emit({ type: 'usage', usage: usage(1) }, 3)
  const panel = page.locator('.run-usage')
  await expect(panel.locator('summary')).toContainText('1 次模型')
  const oldSnapshot = await page.evaluate(async () => {
    const path = '/src/composables/useResearch.ts'
    const research = (await import(path)).useResearch()
    return JSON.parse(JSON.stringify({ runs: research.runs.value, searches: [], sources: [] }))
  })
  let waiting = false
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/research/sessions/contract-session', async route => {
    waiting = true
    await gate
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(oldSnapshot) })
  })
  try {
    await panel.locator('summary').click()
    await panel.getByRole('button', { name: '刷新用量', exact: true }).click()
    await expect.poll(() => waiting).toBe(true)
    await emit({ type: 'usage', usage: usage(2) }, 4)
    // Even a newer SSE sequence can contain an older concurrent ledger read.
    await emit({ type: 'usage', usage: usage(1) }, 5)
    await expect(panel.locator('summary')).toContainText('2 次模型')
    release()
    await expect(panel.getByRole('button', { name: '刷新用量', exact: true })).toBeEnabled()
    await expect(panel.locator('summary')).toContainText('2 次模型')
    await page.evaluate(async snapshot => {
      const path = '/src/composables/useResearch.ts'
      ;(await import(path)).useResearch().applyResearch(snapshot)
    }, oldSnapshot)
    await expect(panel.locator('summary')).toContainText('2 次模型')
  } finally { release() }
})
