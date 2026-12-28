import { openSettings } from './helpers/settings'
import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { installLongConversation } from './fixtures/longConversation'

const fixture = 'http://127.0.0.1:18003'
const artifacts = logPath('appearance-attachments')
test.beforeEach(async ({ page }) => {
  await fs.mkdir(artifacts, { recursive: true })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
})

test('image capability follows the selected model and retains incompatible drafts', async ({ page, request }) => {
  const response = await request.post(fixture + '/api/sessions/', { data: { title: '模型附件兼容性', model_ids: ['fixture-model-0', 'fixture-model-1'] } })
  const id = (await response.json()).id
  await page.route('**/api/models/configs', async route => {
    const upstream = await route.fetch({ url: fixture + '/api/models/configs' })
    const data = await upstream.json()
    data.items.find((model: { id: string }) => model.id === 'fixture-model-1').accepts_image = false
    await route.fulfill({ json: data })
  })
  await page.addInitScript(() => localStorage.setItem('ai-group-theme', 'dark'))
  await page.goto('/')
  await page.locator(`[data-session-id="${id}"] .session-open`).click()
  await page.getByRole('button', { name: /^快速回答/ }).click()
  await page.getByRole('button', { name: '选择模型', exact: true }).click()
  await page.locator('.picker-option').filter({ hasText: '研究模型甲' }).click()
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 32; canvas.height = 32
    canvas.getContext('2d')!.fillRect(0, 0, 32, 32)
    return canvas.toDataURL().split(',')[1]!
  })
  await page.locator('input[type=file]').setInputFiles({ name: 'capability.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') })
  await expect(page.getByRole('button', { name: '预览 capability.png' })).toBeEnabled()
  await page.getByRole('button', { name: '选择模型', exact: true }).click()
  await page.locator('.picker-option').filter({ hasText: '研究模型乙' }).click()
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
  await expect(page.locator('.attachment-limit-error')).toContainText('研究模型乙')
  await expect(page.locator('input[type=file]')).not.toHaveAttribute('accept', /\.png/)
  await expect(page.getByRole('button', { name: '预览 capability.png' })).toBeEnabled()
  await page.screenshot({ path: path.join(artifacts, 'dark-incompatible-model.png'), animations: 'disabled' })
  await page.getByRole('button', { name: '选择模型', exact: true }).click()
  await page.locator('.picker-option').filter({ hasText: '研究模型甲' }).click()
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeEnabled()
  await page.locator('.chat-mode-picker > button').click()
  await page.getByRole('option', { name: /多模型讨论/ }).click()
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
  await page.getByRole('button', { name: '移除 capability.png' }).click()
  await page.locator('input[type=file]').setInputFiles({ name: 'compatible.txt', mimeType: 'text/plain', buffer: Buffer.from('文字资料适用于所有文本模型。') })
  await expect(page.getByRole('button', { name: '预览 compatible.txt' })).toBeEnabled()
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeEnabled()
  await page.getByRole('button', { name: '移除 compatible.txt' }).click()
  await request.delete(fixture + `/api/sessions/${id}`)
})

test('model setup reads declared vision capability and resets it for a manual model ID', async ({ page }) => {
  await page.route('**/api/models/catalog', route => route.fulfill({ json: { items: [
    { id: 'visual-test', name: '视觉模型', context_window: 65536, accepts_image: true },
    { id: 'text-test', name: '文本模型', context_window: 32768, accepts_image: false },
  ] } }))
  await page.goto('/')
  await openSettings(page, '模型配置')
  await page.getByRole('button', { name: '添加模型', exact: true }).click()
  await expect(page.locator('.connection-heading a[href]')).toHaveCount(0)
  await page.getByLabel('API 密钥', { exact: true }).fill('local-test-only')
  await page.getByRole('button', { name: '获取模型列表' }).click()
  await page.locator('.catalog-item').filter({ hasText: '视觉模型' }).click()
  await expect(page.getByRole('checkbox', { name: '支持图片输入' })).toBeChecked()
  await page.locator('.catalog-item').filter({ hasText: '文本模型' }).click()
  await expect(page.getByRole('button', { name: '添加 2 个模型' })).toBeEnabled()
  await page.locator('.selected-capabilities summary').click()
  await expect(page.getByRole('checkbox', { name: '文本模型 支持图片输入' })).not.toBeChecked()
  await expect(page.getByRole('checkbox', { name: '视觉模型 支持图片输入' })).toBeChecked()
  await page.locator('.catalog-item').filter({ hasText: '视觉模型' }).click()
  await page.locator('#setup-model-id').fill('another-model')
  await expect(page.getByRole('checkbox', { name: '支持图片输入' })).not.toBeChecked()
  await expect(page.locator('.image-capability-note')).toContainText('未提供能力信息')
})
test('themes cover workspace pages, persist, and follow the system', async ({ page, request }) => {
  const response = await request.post(fixture + '/api/sessions/', { data: { title: '主题预览', model_ids: ['fixture-model-0', 'fixture-model-1'] } })
  const sessionId = (await response.json()).id
  await page.goto('/')
  await expect(page.locator('.app-shell')).toBeVisible()
  await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
  await expect(page.locator('.task-explanation')).toHaveCount(0)
  await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  for (const theme of ['light', 'dark']) {
  if (theme === 'light') await page.getByRole('button', { name: '切换浅色模式', exact: true }).click()
  else await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
  for (const [name, file] of [['会话', 'chat'], ['模型配置', 'models'], ['知识库', 'knowledge'], ['项目与记忆', 'projects'], ['设置', 'settings']]) {
    if (file === 'chat') {
      if (await page.locator('.settings-workspace').isVisible()) await page.getByRole('button', { name: '返回会话', exact: true }).click()
    } else await openSettings(page, name === '设置' ? '外观' : name!)
    await expect(page.locator(file === 'chat' ? '.composer' : '.page-title')).toBeVisible()
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: path.join(artifacts, `${theme}-${file}.png`), fullPage: true, animations: 'disabled' })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const background = await page.locator('body').evaluate(el => getComputedStyle(el).backgroundColor)
    expect(background).toBe(theme === 'dark' ? 'rgb(25, 26, 29)' : 'rgb(255, 255, 255)')
  }
  }
  await page.locator('.theme-option.system').click()
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  const collapse = page.locator('.sidebar').getByRole('button', { name: '收起侧栏' })
  if (await collapse.isVisible()) await collapse.click()
  await page.screenshot({ path: path.join(artifacts, 'dark-settings-mobile.png'), fullPage: true, animations: 'disabled' })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await request.delete(fixture + `/api/sessions/${sessionId}`)
})

test('file selection, drop, paste, retry, preview and sent attachments survive reload', async ({ page, request }) => {
  const session = await request.post(fixture + '/api/sessions/', { data: { title: '附件交互验证', model_ids: ['fixture-model-0'] } })
  const id = (await session.json()).id
  await page.goto('/')
  await page.locator(`[data-session-id="${id}"] .session-open`).click()
  await page.getByRole('button', { name: /^快速回答/ }).click()
  await page.getByRole('button', { name: '切换深色模式' }).click()
  await expect(page.locator('.attachment-guide')).toHaveCount(0)
  await expect(page.getByText('附件格式与限制')).toHaveCount(0)
  await expect(page.locator('input[type=file]')).toHaveAttribute('accept', /\.csv/)
  await page.screenshot({ path: path.join(artifacts, 'dark-clean-composer.png'), animations: 'disabled' })
  await expect(page.getByRole('switch', { name: '联网搜索' })).toHaveAttribute('aria-checked', 'false')
  await page.getByRole('switch', { name: '联网搜索' }).press('Space')
  await expect(page.getByRole('switch', { name: '联网搜索' })).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('switch', { name: '联网搜索' }).press('Space')
  let failUpload = true
  await page.route('**/api/attachments', route => {
    if (failUpload && route.request().method() === 'POST') { failUpload = false; return route.fulfill({ status: 503, json: { detail: '模拟网络中断，请重试' } }) }
    return route.fallback()
  })
  await page.locator('input[type=file]').setInputFiles({ name: '计划.txt', mimeType: 'text/plain', buffer: Buffer.from('附件中的重要约束：每周投入五小时，预算4173元。') })
  await expect(page.getByRole('alert')).toContainText('模拟网络中断')
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
  await page.screenshot({ path: path.join(artifacts, 'dark-upload-error.png') })
  await page.getByRole('button', { name: '重试 计划.txt' }).click()
  await expect(page.getByRole('button', { name: '预览 计划.txt' })).toBeEnabled()
  await page.getByRole('button', { name: '预览 计划.txt' }).click()
  await expect(page.getByRole('dialog')).toContainText('预算4173元')
  const downloading = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载附件' }).click()
  const downloaded = await downloading
  expect(await fs.readFile((await downloaded.path())!, 'utf8')).toContain('预算4173元')
  await page.screenshot({ path: path.join(artifacts, 'dark-document-preview.png') })
  await page.keyboard.press('Escape')
  await page.locator('.composer').evaluate(el => {
    const data = new DataTransfer(); data.items.add(new File(['拖入的补充资料'], '补充.md', { type: 'text/markdown' }))
    el.dispatchEvent(new DragEvent('dragenter', { bubbles: true, dataTransfer: data }))
    el.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: data }))
  })
  await expect(page.getByRole('button', { name: '预览 补充.md' })).toBeEnabled()
  await page.locator('#message-input').evaluate(el => {
    const data = new DataTransfer(); data.items.add(new File(['复制后粘贴的文件内容'], '粘贴.txt', { type: 'text/plain' }))
    el.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: data }))
  })
  await expect(page.getByRole('button', { name: '预览 粘贴.txt' })).toBeEnabled()
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 120; canvas.height = 80
    const ctx = canvas.getContext('2d')!; ctx.fillStyle = '#80b5e8'; ctx.fillRect(0, 0, 120, 80)
    ctx.fillStyle = '#202124'; ctx.fillText('AI Group', 24, 44)
    return canvas.toDataURL().split(',')[1]!
  })
  await page.locator('#message-input').evaluate((el, png) => {
    const bytes = Uint8Array.from(atob(png), char => char.charCodeAt(0))
    const data = new DataTransfer(); data.items.add(new File([bytes], '截图.png', { type: 'image/png' }))
    el.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: data }))
  }, png)
  await expect(page.getByRole('button', { name: '预览 截图.png' })).toBeEnabled()
  await page.getByRole('button', { name: '预览 截图.png' }).click()
  await expect(page.getByRole('dialog').locator('img')).toBeVisible()
  await page.screenshot({ path: path.join(artifacts, 'dark-image-preview.png') })
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '移除 补充.md' }).click()
  await expect(page.getByRole('button', { name: '预览 补充.md' })).toHaveCount(0)
  await page.screenshot({ path: path.join(artifacts, 'dark-composer-files.png') })
  await page.setViewportSize({ width: 390, height: 844 })
  const collapse = page.locator('.sidebar').getByRole('button', { name: '收起侧栏' })
  if (await collapse.isVisible()) await collapse.click()
  await page.screenshot({ path: path.join(artifacts, 'dark-composer-mobile.png'), animations: 'disabled' })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.getByLabel('消息', { exact: true }).fill('根据附件安排计划。')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  await expect(page.locator('.sent-attachments')).toContainText('计划.txt')
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 30000 })
  await page.reload()
  await expect(page.locator('.sent-attachments')).toContainText('粘贴.txt')
  const calls = await (await request.get(fixture + '/__test/inputs')).json()
  expect(calls.some((call: { input: string }) => call.input.includes('预算4173元'))).toBe(true)
  await request.delete(fixture + `/api/sessions/${id}`)
})

test('dark conversation, Markdown, model dialog and context controls remain readable', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.snapshot.runs[0]!.status = 'done'
  await page.addInitScript(() => localStorage.setItem('ai-group-theme', 'dark'))
  await page.goto('/')
  await expect(page.locator('.final-answer')).toBeVisible()
  await page.locator('.final-answer pre').scrollIntoViewIfNeeded()
  await page.screenshot({ path: path.join(artifacts, 'dark-conversation-markdown.png'), animations: 'disabled' })
  const code = page.locator('.final-answer pre')
  expect(await code.evaluate(el => getComputedStyle(el).color)).not.toBe('rgb(0, 0, 0)')
  await openSettings(page, '模型配置')
  await page.getByRole('button', { name: '添加模型', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.screenshot({ path: path.join(artifacts, 'dark-model-dialog.png'), animations: 'disabled' })
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '返回会话', exact: true }).click()
  await page.locator('.project-context-bar summary').click()
  await expect(page.getByText('使用记忆和决策', { exact: true })).toBeVisible()
  await page.screenshot({ path: path.join(artifacts, 'dark-context-expanded.png'), animations: 'disabled' })
})
