import type { Page } from '@playwright/test'
import type { Message, ResearchRun, ResearchSnapshot, Session } from '../../src/types'

export function longConversation(count: number, sessionId = 'performance-session') {
  const markdown = '## 方案与依据\n\n' + '根据目前的预算、时间和资料，先完成基础部分，再检查投入是否符合预期。保留尚未确认的假设，并在下一次复盘中核实。'.repeat(8)
    + '\n\n| 阶段 | 时间 | 产出 |\n| --- | --- | --- |\n| 起步 | 两周 | 基础记录 |\n| 复盘 | 一周 | 修订计划 |\n\n```python\nfor week in range(3):\n    review(week, budget=5100)\n```\n\n'
  const messages: Message[] = []
  const runs: ResearchRun[] = []
  for (let round = 1; round <= count; round++) {
    const runId = `${sessionId}-run-${round}`
    const createdAt = new Date(Date.UTC(2026, 0, 1, 0, round)).toISOString()
    const add = (name: string, phase: Message['phase'], model = 0) => messages.push({
      id: `${sessionId}-${round}-${name}`, session_id: sessionId, type: name === 'user' ? 'user' : 'ai',
      model_id: name === 'user' ? undefined : `fixture-model-${model}`, phase, round,
      content: name === 'user' ? `第 ${round} 次复盘：根据新的约束调整安排。` : markdown + `本轮标识 ${round}-${name}。`,
      metadata: { run_id: runId, status: 'complete' }, created_at: createdAt,
    })
    add('user', 'idle'); add('proposal-a', 'proposal'); add('proposal-b', 'proposal', 1)
    add('review-a', 'debate'); add('review-b', 'debate', 1); add('answer', 'aggregation')
    runs.push({ id: runId, round, mode: 'discussion', status: round === count ? 'running' : 'done',
      options: { web_search: false }, context_snapshot: {}, stats: {}, created_at: createdAt })
  }
  const session: Session = { id: sessionId, title: `${count} 轮模拟规划`, title_status: 'complete', preview: '',
    model_ids: ['fixture-model-0', 'fixture-model-1'], phase: 'aggregation', is_discussing: true,
    message_count: messages.length, messages, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-02T00:00:00Z' }
  const snapshot: ResearchSnapshot = { runs, sources: [], searches: [] }
  return { session, snapshot, markdown }
}

export async function installLongConversation(page: Page, count: number, apiPort = 18003) {
  const data = longConversation(count)
  await page.addInitScript(() => {
    const streams: unknown[] = []
    Object.assign(window, { conversationStreams: streams })
    class FixtureStream {
      onmessage: ((event: MessageEvent) => void) | null = null
      onopen = null
      onerror = null
      closed = false
      constructor(readonly url: string) { streams.push(this); Object.assign(window, { conversationStream: this }) }
      close() { this.closed = true }
    }
    window.EventSource = FixtureStream as unknown as typeof EventSource
  })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname === '/api/sessions/') return route.fulfill({ json: { items: [{ ...data.session, messages: undefined }] } })
    if (url.pathname === `/api/sessions/${data.session.id}`) return route.fulfill({ json: data.session })
    if (url.pathname === `/api/research/sessions/${data.session.id}`) return route.fulfill({ json: data.snapshot })
    return route.continue({ url: `http://127.0.0.1:${apiPort}` + url.pathname + url.search })
  })
  return data
}
