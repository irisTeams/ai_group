import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { installLongConversation } from './fixtures/longConversation'

test('scroll remains responsive with long answers, usage history and incoming text', async ({ page }) => {
  const data = await installLongConversation(page, 12)
  for (const message of data.session.messages!) if (message.type === 'ai') message.content = data.markdown.repeat(12)
  for (const run of data.snapshot.runs) {
    run.options.web_search = true
    run.stats.usage = { revision: 180, limits: { enforce_limits: false, max_model_calls: 40, max_search_calls: 12,
      max_total_tokens: 300000, max_output_tokens: 16384, max_response_models: 6 }, model_calls: 90, search_calls: 21,
      reported_input_tokens: 220000, reported_output_tokens: 64000, unreported_model_calls: 0, accounted_tokens: 284000,
      running_calls: 0, blocked_calls: 0, overrun_tokens: 0,
      calls: Array.from({ length: 90 }, (_, n) => ({ id: `${run.id}-call-${n}`, model_id: 'fixture-model-0',
        kind: 'model', phase: 'file_reading', status: 'complete', input_tokens: 2000, output_tokens: 700, reserved_tokens: 0, elapsed_ms: 18000 })) }
    for (let n = 0; n < 21; n++) {
      const id = `${run.id}-search-${n}`
      data.snapshot.searches.push({ id, run_id: run.id, model_id: 'fixture-model-0', phase: 'proposal', query: `架构评审模拟查询 ${n}`,
        provider: 'fixture', status: 'complete', result_count: 5, created_at: run.created_at })
      for (let i = 0; i < 5; i++) data.snapshot.sources.push({ id: `${id}-source-${i}`, run_id: run.id, search_id: id,
        model_id: 'fixture-model-0', kind: 'web', title: '模拟技术参考', url: 'https://example.com/reference',
        excerpt: '用于性能测试的资料，不包含真实产品内容。'.repeat(20), locator: {}, retrieved_at: run.created_at })
    }
  }
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(12)
  await expect(page.locator('.final-answer').last()).toContainText('方案与依据')
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
  if (process.env.PERFORMANCE_PROFILE) { await cdp.send('Profiler.enable'); await cdp.send('Profiler.start') }
  const result = await page.evaluate(async content => {
    const scroll = document.querySelector<HTMLElement>('.messages-scroll')!
    scroll.scrollTop = Math.max(1000, scroll.scrollHeight / 2)
    await new Promise(resolve => setTimeout(resolve, 500))
    const times: number[] = [], longTasks: number[] = []
    const observer = new PerformanceObserver(list => longTasks.push(...list.getEntries().map(item => item.duration)))
    observer.observe({ type: 'longtask', buffered: false })
    let previous = performance.now(), sequence = 0
    const timer = setInterval(() => {
      const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
      const id = `performance-session-run-12:${++sequence}`
      stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({ type: 'chunk',
        session_id: 'performance-session', run_id: 'performance-session-run-12', sequence, event_id: id,
        msg_id: 'performance-session-12-answer', content: content + '\n\n实时补充。'.repeat(sequence) }) }))
    }, 160)
    await new Promise<void>(resolve => {
      const frame = (now: number) => {
        times.push(now - previous); previous = now
        scroll.scrollTop += times.length % 240 < 120 ? -22 : 22
        // A high-refresh display can reach 240 frames in less than 11 timer intervals.
        // Require both enough frames and at least 15 incoming stream updates.
        if (times.length < 240 || sequence < 15) requestAnimationFrame(frame)
        else resolve()
      }
      requestAnimationFrame(frame)
    })
    clearInterval(timer); observer.disconnect()
    const sorted = [...times.slice(2)].sort((a, b) => a - b)
    return { frames: sorted.length, p95: sorted[Math.floor(sorted.length * .95)], p99: sorted[Math.floor(sorted.length * .99)],
      maximum: Math.max(...sorted), over50: sorted.filter(value => value > 50).length, longTasks: longTasks.length,
      longTaskMs: longTasks.reduce((a, b) => a + b, 0), domNodes: document.querySelectorAll('*').length,
      incomingUpdates: sequence, scrollTop: scroll.scrollTop }
  }, data.session.messages!.at(-1)!.content)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 })
  const directory = logPath('conversation-performance')
  await fs.mkdir(directory, { recursive: true })
  if (process.env.PERFORMANCE_PROFILE) {
    const profile = await cdp.send('Profiler.stop')
    await fs.writeFile(path.join(directory, 'cpu-profile.json'), JSON.stringify(profile))
  }
  const label = process.env.PERFORMANCE_BASELINE ? 'baseline' : 'optimized'
  await fs.writeFile(path.join(directory, `${label}.json`), JSON.stringify(result, null, 2))
  console.log(`SCROLL_${label}: ${JSON.stringify(result)}`)
  expect(result.incomingUpdates).toBeGreaterThan(10)
  if (!process.env.PERFORMANCE_BASELINE) {
    expect(result.p95).toBeLessThan(40)
    expect(result.over50 / result.frames).toBeLessThan(.05)
    expect(await page.locator('.run-usage:not([open]) tbody tr').count()).toBe(0)
  }
})
