import { test, expect } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

test('file progress survives old snapshots, rejects invalid counters, and closes with the run', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.phase = 'proposal'
  const run = data.snapshot.runs[0]!
  run.created_at = new Date().toISOString()
  run.stats.reading = { revision: 1, updated_at: new Date().toISOString(), documents: [{ id: 'plan', name: '产品规划.pdf',
    stage: 'visual', completed: 0, total: 2, cached: 0, status: 'running', detail: '' }] }
  await page.goto('/')
  const progress = page.locator('.stream-progress')
  await expect(progress).toContainText('产品规划.pdf')
  await expect(progress).toContainText('识别页面 0 / 2')
  const emit = (event: object, sequence: number) => page.evaluate(({ event, sequence }) => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    const id = `performance-session-run-1:${sequence}`
    stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({
      session_id: 'performance-session', run_id: 'performance-session-run-1', sequence, event_id: id, ...event }) }))
  }, { event, sequence })
  const reading = (revision: number, completed: number) => ({ ...run.stats.reading!, revision,
    documents: [{ ...run.stats.reading!.documents[0]!, completed, cached: completed }] })
  await emit({ type: 'file_progress', progress: reading(99, 3) }, 999)
  await expect(progress).toContainText('0 / 2')
  await emit({ type: 'file_progress', progress: reading(2, 1) }, 1)
  await expect(progress).toContainText('1 / 2')
  await expect(progress).toContainText('复用 1 项')
  await emit({ type: 'file_progress', progress: reading(1, 0) }, 2)
  await page.evaluate(async snapshot => {
    const path = '/src/composables/useResearch.ts'
    ;(await import(path)).useResearch().applyResearch(snapshot)
  }, data.snapshot)
  await expect(progress).toContainText('1 / 2')
  await page.getByRole('button', { name: /切换.*深色|深色模式/ }).click()
  await expect(progress).toContainText('产品规划.pdf')
  data.session.is_discussing = false
  data.session.phase = 'cancelled'
  run.status = 'cancelled'
  await emit({ type: 'cancel', status: 'cancelled' }, 3)
  await expect(progress).toHaveCount(0)
  await expect(page.locator('.run-notice')).toContainText('已停止')
})

test('usage and search contents mount only on expansion and remain keyboard accessible', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.snapshot.runs[0]!.options.web_search = true
  data.snapshot.searches.push({ id: 'search', run_id: data.snapshot.runs[0]!.id, model_id: 'fixture-model-0', phase: 'proposal',
    query: 'test query', provider: 'fixture', status: 'complete', result_count: 0, created_at: new Date().toISOString() })
  await page.goto('/')
  const details = page.locator('.research-details')
  await expect(details.locator('.search-step')).toHaveCount(0)
  await details.locator('summary').focus()
  await page.keyboard.press('Enter')
  await expect(details.locator('.search-query')).toHaveText('test query')
  await page.keyboard.press('Enter')
  await expect(details.locator('.search-step')).toHaveCount(0)
})
