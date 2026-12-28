import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

const fixture = 'http://127.0.0.1:18003'

test('last message edits in place, keeps attachments and drafts, and persists the replacement', async ({ page, request }) => {
  const created = await request.post(fixture + '/api/sessions/', { data: { title: '消息编辑验证', model_ids: ['fixture-model-0'] } })
  const sessionId = (await created.json()).id
  const send = async (message: string, attachmentIds: string[] = []) => {
    const response = await request.post(fixture + '/api/chat/send', { data: {
      session_id: sessionId, model_id: 'fixture-model-0', message, attachment_ids: attachmentIds,
    } })
    expect(response.status()).toBe(202)
    await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + sessionId)).json()).is_discussing).toBe(false)
    return response.json()
  }
  await send('第一轮需要保留的约束。')
  const file = await request.post(fixture + '/api/attachments', { multipart: { file: { name: '规划.txt', mimeType: 'text/plain', buffer: Buffer.from('文件中的约束需要保留。') } } })
  const attachment = await file.json()
  const old = await send('最后一条原始问题。', [attachment.id])
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  await page.goto('/')
  await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
  const edit = page.getByRole('button', { name: '编辑消息', exact: true })
  await expect(edit).toHaveCount(1)
  await page.getByLabel('消息', { exact: true }).fill('保留在主输入框的草稿')
  await page.locator('.user-message').last().hover()
  await edit.click()
  const textarea = page.getByRole('textbox', { name: '编辑消息内容' })
  await expect(textarea).toHaveValue('最后一条原始问题。')
  await textarea.fill('这次修改取消')
  await textarea.press('Escape')
  await expect(textarea).toHaveCount(0)
  await expect(edit).toBeFocused()
  await edit.click()
  await textarea.fill('  ')
  await expect(page.getByRole('button', { name: '重新发送', exact: true })).toBeDisabled()
  await textarea.fill('修改后的问题：请重新比较技术路线。\n同时保留文档里的限制。')
  const editor = page.getByRole('form', { name: '编辑最后一条消息' })
  const scroll = page.locator('.messages-scroll')
  await expect.poll(async () => (await editor.boundingBox())!.y - (await scroll.boundingBox())!.y).toBeGreaterThanOrEqual(0)
  const directory = logPath('message-edit')
  await fs.mkdir(directory, { recursive: true })
  await page.screenshot({ path: path.join(directory, 'editor-light.png') })
  await page.getByRole('button', { name: /切换.*深色|深色模式/ }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '收起侧栏', exact: true }).first().click()
  await expect(page.locator('.sidebar')).toBeHidden()
  await page.getByRole('form', { name: '编辑最后一条消息' }).scrollIntoViewIfNeeded()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.screenshot({ path: path.join(directory, 'editor-dark-mobile.png') })
  const submitted = page.waitForResponse(response => response.url().endsWith(`/messages/${old.user_msg.id}/resend`))
  await textarea.press('Control+Enter')
  expect((await submitted).status()).toBe(202)
  await expect(page.locator('.user-bubble').last()).toContainText('修改后的问题')
  await expect(page.locator('.user-bubble')).toHaveCount(2)
  await expect(page.getByText('最后一条原始问题。', { exact: true })).toHaveCount(0)
  await expect(page.getByLabel('消息', { exact: true })).toHaveValue('保留在主输入框的草稿')
  await expect(page.getByRole('button', { name: '预览 规划.txt' })).toHaveCount(1)
  await expect(page.locator('.text-answer')).toHaveCount(2)
  await expect(edit).toBeEnabled({ timeout: 20_000 })
  await page.reload()
  await expect(page.locator('.user-bubble').last()).toContainText('修改后的问题')
  await expect(page.locator('.user-bubble')).toHaveCount(2)
  await expect(page.locator('.round-rule').last()).toHaveText('第 2 轮')
  const persisted = await (await request.get(fixture + '/api/sessions/' + sessionId)).json()
  expect(persisted.messages.filter((message: { type: string }) => message.type === 'user')).toHaveLength(2)
  expect(persisted.messages.find((message: { type: string; round: number }) => message.type === 'user' && message.round === 3).metadata.attachments[0].id).toBe(attachment.id)
})

test('failed resend retains edited text and retries with the same request id', async ({ page, request }) => {
  const created = await request.post(fixture + '/api/sessions/', { data: { title: '重发失败验证', model_ids: ['fixture-model-0'] } })
  const sessionId = (await created.json()).id
  await request.post(fixture + '/api/chat/send', { data: { session_id: sessionId, model_id: 'fixture-model-0', message: '可以编辑的问题。' } })
  await expect.poll(async () => (await (await request.get(fixture + '/api/sessions/' + sessionId)).json()).is_discussing).toBe(false)
  const keys: string[] = []
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname.endsWith('/resend')) {
      keys.push(route.request().postDataJSON().request_id)
      if (keys.length === 1) return route.fulfill({ status: 503, json: { detail: '模拟服务暂不可用' } })
    }
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  await page.goto('/')
  await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
  await page.locator('.user-message').last().hover()
  await page.getByRole('button', { name: '编辑消息', exact: true }).click()
  const textarea = page.getByRole('textbox', { name: '编辑消息内容' })
  await textarea.fill('失败后不丢失的修改')
  await page.getByRole('button', { name: '重新发送', exact: true }).click()
  await expect(page.getByText('模拟服务暂不可用')).toBeVisible()
  await expect(textarea).toHaveValue('失败后不丢失的修改')
  await page.getByRole('button', { name: '重新发送', exact: true }).click()
  await expect(page.locator('.user-bubble').last()).toHaveText('失败后不丢失的修改')
  expect(keys).toHaveLength(2)
  expect(keys[0]).toBe(keys[1])
})
