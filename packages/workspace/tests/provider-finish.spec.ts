import { expect, test } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

const fixture = 'http://127.0.0.1:18003'

for (const mode of ['single', 'discussion']) {
  for (const reason of ['content_filter', 'length']) {
    test(`${mode} preserves ${reason} output and reason through reload`, async ({ page, request }) => {
      const key = `finish-fixture-${reason}-${randomUUID()}`
      const response = await request.post(fixture + '/api/sessions/', { data: {
        title: key, model_ids: ['fixture-model-0', 'fixture-model-1'], use_memory: false, recall_history: false,
      } })
      expect(response.status()).toBe(201)
      const id = (await response.json()).id as string
      await page.route('**/api/**', route => {
        const url = new URL(route.request().url())
        return url.pathname.startsWith('/api/')
          ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
      })
      await page.goto('/')
      await page.locator(`[data-session-id="${id}"] .session-open`).click()
      if (mode === 'single') {
        await page.getByRole('button', { name: '对话模式：多模型讨论' }).click()
        await page.getByRole('option', { name: /单模型聊天/ }).click()
      }
      await page.getByLabel('消息', { exact: true }).fill(key + ' 请比较两个方案。')
      const accepted = page.waitForResponse(reply => reply.status() === 202
        && new URL(reply.url()).pathname === (mode === 'single' ? '/api/chat/send' : '/api/discussion/start'))
      await page.getByRole('button', { name: '发送消息', exact: true }).click()
      await accepted
      await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 30_000 })
      const container = page.locator(mode === 'single' ? '.text-answer' : '.proposal-workbench')
      const label = reason === 'content_filter' ? '服务商中止' : '输出未完成'
      await expect(container.getByRole('status')).toContainText(label)
      await expect(container).toContainText('供应商中止前已返回的部分内容。')
      await expect(container.locator('.status-ring.success')).toHaveCount(0)
      await expect(page.locator('.save-record-actions')).toHaveCount(0)
      const saved = await (await request.get(fixture + '/api/sessions/' + id)).json()
      const answers = saved.messages.filter((message: { type: string }) => message.type === 'ai')
      expect(answers).toHaveLength(mode === 'single' ? 1 : 2)
      for (const answer of answers) {
        expect(answer.content).toBe('供应商中止前已返回的部分内容。')
        expect(answer.metadata.status).toBe('failed')
        expect(answer.metadata.finish_reason).toBe(reason)
      }
      const snapshot = await (await request.get(fixture + '/api/research/sessions/' + id)).json()
      expect(snapshot.runs[0].status).toBe('failed')
      expect(snapshot.runs[0].options.model_response_protocol_version).toBe(2)
      await page.setViewportSize({ width: 390, height: 844 })
      await page.keyboard.press('Escape')
      await expect(container.getByRole('status')).toContainText(label)
      await container.scrollIntoViewIfNeeded()
      expect(await page.locator('.messages-scroll').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0)
      const directory = logPath('provider-finish-ui')
      await fs.mkdir(directory, { recursive: true })
      await page.screenshot({ path: path.join(directory, `${mode}-${reason}.png`), animations: 'disabled' })
      await page.setViewportSize({ width: 1366, height: 960 })
      await page.reload()
      await page.locator(`[data-session-id="${id}"] .session-open`).click()
      await expect(container.getByRole('status')).toContainText(label)
      await expect(container).toContainText('供应商中止前已返回的部分内容。')
      const calls = (await (await request.get(fixture + '/__test/inputs')).json())
        .filter((call: { method: string; input: string }) => call.method === 'stream' && call.input.includes(key))
      expect(calls).toHaveLength(mode === 'single' ? 1 : 2)
    })
  }
}
