import { expect, test } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { selectSettings } from './helpers/settings'

const fixture = 'http://127.0.0.1:18003'

test('personal memory reaches every participant, can be corrected, archived, disabled and forgotten', async ({ page, request }) => {
  const settingsUrl = fixture + '/api/memory/settings'
  const original = await (await request.get(settingsUrl)).json()
  const ids: string[] = []
  const errors: string[] = []
  let settingsReads = 0
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/memory/settings' && route.request().method() === 'GET') settingsReads++
    return url.pathname.startsWith('/api/') ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
  })
  const inputs = async () => (await (await request.get(fixture + '/__test/inputs')).json()) as {
    method: string, input: string, model: string
  }[]
  const memories = async () => (await (await request.get(fixture + '/api/memory/items')).json()).items as {
    id: string, content: string, version: number, sources: { session_id: string }[]
  }[]
  async function send(id: string, task: string, message: string) {
    await page.locator('[data-session-id="' + id + '"] .session-open').click()
    await page.getByRole('button', { name: new RegExp('^' + task) }).click()
    await page.getByLabel('消息', { exact: true }).fill(message)
    const received = page.waitForResponse(response => response.status() === 202 &&
      /\/api\/(chat\/send|discussion\/start)$/.test(response.url()))
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await received
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 30000 })
  }
  try {
    await request.put(settingsUrl, { data: { ...original, enabled: true, suggest_after_run: true } })
    for (const title of ['称呼偏好记录', '跨会话决策', '遗忘后检查', '关闭记忆后规划']) {
      const response = await request.post(fixture + '/api/sessions/', { data: {
        title, model_ids: ['fixture-model-0', 'fixture-model-1'],
      } })
      expect(response.status()).toBe(201)
      ids.push((await response.json()).id)
    }
    const { project_id } = await (await request.get(fixture + '/api/sessions/fixture-session/context')).json()
    expect(project_id).toBeTruthy()
    const link = await request.put(fixture + '/api/sessions/' + ids[3] + '/context', {
      data: { project_id, use_memory: true, recall_history: true },
    })
    expect(link.ok()).toBe(true)
    await page.goto('/')
    const start = (await inputs()).length
    await send(ids[0]!, '快速回答', '以后请叫我小柚。以后请用中文回答。')
    await expect(page.locator('.memory-status')).toContainText('已自动记录 2 条记忆')
    expect((await inputs()).slice(start).some(row => row.input.includes('user_messages'))).toBe(false)
    await page.locator('.memory-status').getByRole('button', { name: '管理个人记忆' }).click()
    const records = page.locator('.memory-item')
    const search = page.getByRole('searchbox', { name: '搜索记忆' })
    await expect(records.filter({ hasText: '小柚' })).toHaveCount(1)
    const artifacts = logPath('personal-memory')
    await mkdir(artifacts, { recursive: true })
    for (const width of [1366, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 })
      await page.screenshot({ path: path.join(artifacts, 'personal-' + width + '.png'), animations: 'disabled' })
      expect(await page.locator('.memory-board').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
    }
    await page.setViewportSize({ width: 1366, height: 960 })
    await search.fill('小柚')
    await expect(records).toHaveCount(1)
    await records.getByRole('button', { name: '编辑' }).click()
    await page.getByLabel('记忆内容').fill('以后请叫我小橘。')
    await page.getByRole('button', { name: '保存记忆', exact: true }).click()
    await expect(records.filter({ hasText: '小橘' })).toContainText('手动记录')
    await records.filter({ hasText: '用中文回答' }).getByRole('button', { name: '归档' }).click()
    await expect(records.filter({ hasText: '用中文回答' })).toHaveCount(0)
    await page.getByRole('tab', { name: '已归档 / 驳回' }).click()
    await expect(records.filter({ hasText: '用中文回答' })).toHaveCount(1)
    await page.getByRole('button', { name: '返回会话' }).click()
    const before = (await inputs()).length
    await send(ids[1]!, '决策建议', '请对比课程方案')
    const participantCalls = (await inputs()).slice(before).filter(row => row.method === 'stream')
    expect(new Set(participantCalls.map(row => row.model)).size).toBe(2)
    for (const row of participantCalls) {
      expect(row.input).toContain('小橘')
      expect(row.input).not.toContain('小柚')
      expect(row.input).not.toContain('以后请用中文回答')
    }
    const panel = page.locator('.run-context-summary')
    await panel.locator('summary').first().click()
    await expect(panel).toContainText('小橘')
    await panel.getByRole('button', { name: '管理个人记忆' }).click()
    await expect(page.getByRole('tab', { name: '已记录', exact: true })).toHaveAttribute('aria-selected', 'true')
    await records.filter({ hasText: '小橘' }).getByRole('button', { name: '遗忘' }).click()
    await page.getByRole('dialog').getByRole('button', { name: '遗忘记忆' }).click()
    await expect(records.filter({ hasText: '小橘' })).toHaveCount(0)
    await selectSettings(page, '记忆偏好')
    await page.getByRole('switch', { name: '使用长期记忆' }).click()
    await page.getByRole('button', { name: '保存记忆设置' }).click()
    await expect(page.getByRole('status').filter({ hasText: '记忆设置已保存' })).toBeVisible()
    await page.getByRole('button', { name: '返回会话' }).click()
    await expect(page.locator('.project-context-bar summary')).toContainText('全局记忆已关闭')
    const disabled = (await inputs()).length
    await send(ids[2]!, '快速回答', '请记住，以后请叫我阿蓝。')
    await expect(page.locator('.memory-status')).toContainText('本轮记忆已关闭，没有自动保存')
    expect((await inputs()).slice(disabled).some(row => row.input.includes('小橘'))).toBe(false)
    expect((await memories()).some(item => item.content.includes('阿蓝') || item.content.includes('小橘'))).toBe(false)
    const reads = settingsReads
    await page.locator('[data-session-id="' + ids[3] + '"] .session-open').click()
    await page.getByRole('button', { name: /^项目规划/ }).click()
    await page.getByLabel('消息', { exact: true }).fill('继续上周的规划')
    await expect(page.locator('.composer-alert')).toContainText('在记忆偏好中开启长期记忆')
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
    await page.getByLabel('消息', { exact: true }).press('Enter')
    await expect(page.getByLabel('消息', { exact: true })).toHaveValue('继续上周的规划')
    expect(settingsReads).toBe(reads)
    expect(errors).toEqual([])
  } finally {
    await request.put(settingsUrl, { data: original })
    for (const item of await memories()) {
      if (item.sources.some(source => ids.includes(source.session_id))) {
        await request.delete(fixture + '/api/memory/items/' + item.id + '?expected_version=' + item.version)
      }
    }
    for (const id of ids) await request.delete(fixture + '/api/sessions/' + id)
  }
})
