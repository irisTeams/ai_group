import { expect, test } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

const fixture = 'http://127.0.0.1:18003'

test('decision and milestone changes survive a new session and reload', async ({ page, request }) => {
  const key = 'decision-changes-' + randomUUID()
  const projectResponse = await request.post(fixture + '/api/projects', { data: { name: key } })
  expect(projectResponse.status()).toBe(201)
  const projectId = (await projectResponse.json()).id as string
  const decisionBody = { title: '学习路线', choice: '计划 A', review_condition: '两周未推进时复盘',
    milestones: [{ id: 'foundation', title: '基础练习', status: 'todo' }] }
  const decisionResponse = await request.post(`${fixture}/api/projects/${projectId}/decisions`, { data: decisionBody })
  expect(decisionResponse.status()).toBe(201)
  const decisionId = (await decisionResponse.json()).id as string
  const sessions: string[] = []
  for (const title of [key + '-before', key + '-after']) {
    const created = await request.post(fixture + '/api/sessions/', { data: {
      title, model_ids: ['fixture-model-0', 'fixture-model-1'], use_memory: true, recall_history: false,
    } })
    expect(created.status()).toBe(201)
    const id = (await created.json()).id as string
    const linked = await request.put(`${fixture}/api/sessions/${id}/context`, { data: {
      project_id: projectId, use_memory: true, recall_history: false,
    } })
    expect(linked.ok()).toBe(true)
    sessions.push(id)
  }
  const first = await request.post(fixture + '/api/chat/send', { data: {
    session_id: sessions[0], model_id: 'fixture-model-0', message: '检查学习路线。',
  } })
  expect(first.status()).toBe(202)
  await expect.poll(async () => (await (await request.get(`${fixture}/api/research/sessions/${sessions[0]}`)).json()).runs[0].status).toBe('done')
  const before = await (await request.get(`${fixture}/api/research/sessions/${sessions[0]}`)).json()
  const changed = await request.put(`${fixture}/api/projects/${projectId}/decisions/${decisionId}`, { data: {
    ...decisionBody, choice: '计划 B', expected_version: 1,
    milestones: [{ id: 'foundation', title: '基础练习', status: 'done', progress: '练习已完成' }],
  } })
  expect(changed.status()).toBe(200)
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    return url.pathname.startsWith('/api/')
      ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
  })
  await page.goto('/')
  await page.locator(`[data-session-id="${sessions[1]}"] .session-open`).click()
  await page.getByRole('button', { name: /^对话模式：/ }).click()
  await page.getByRole('option', { name: /单模型聊天/ }).click()
  await page.getByLabel('消息', { exact: true }).fill('根据当前进展说明如何调整路线。')
  const accepted = page.waitForResponse(response => response.status() === 202 && new URL(response.url()).pathname === '/api/chat/send')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  await accepted
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 30_000 })
  const summary = page.locator('.run-context-summary')
  await summary.locator('summary').first().click()
  await expect(summary.locator('.context-changes')).toContainText('决策：学习路线 · 选择：计划 A → 计划 B')
  await expect(summary.locator('.context-changes')).toContainText('里程碑：基础练习 · 状态：未开始 → 已完成')
  await expect(summary.locator('.context-changes')).toContainText('进展：未记录 → 练习已完成')
  const current = await (await request.get(`${fixture}/api/research/sessions/${sessions[1]}`)).json()
  expect(current.runs[0].context_snapshot.schema_version).toBe(2)
  const preserved = await (await request.get(`${fixture}/api/research/sessions/${sessions[0]}`)).json()
  expect(preserved.runs[0].context_snapshot).toEqual(before.runs[0].context_snapshot)
  const directory = logPath('decision-changes-ui')
  await fs.mkdir(directory, { recursive: true })
  await page.screenshot({ path: path.join(directory, 'desktop.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.keyboard.press('Escape')
  await summary.scrollIntoViewIfNeeded()
  expect(await page.locator('.messages-scroll').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0)
  await page.screenshot({ path: path.join(directory, 'mobile.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 1366, height: 960 })
  await page.reload()
  await page.locator(`[data-session-id="${sessions[1]}"] .session-open`).click()
  await summary.locator('summary').first().click()
  await expect(summary.locator('.context-changes')).toContainText('计划 A → 计划 B')
  await expect(summary.locator('.context-changes')).toContainText('未开始 → 已完成')
})
