import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { openSettings } from './helpers/settings'

const fixture = 'http://127.0.0.1:18003'
const artifacts = logPath('knowledge-models')
test.beforeEach(async ({ page }) => {
  await fs.mkdir(artifacts, { recursive: true })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
})

test('custom knowledge models share one settings page and preserve saved keys', async ({ page, request }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/')
  await openSettings(page, '模型配置')
  await page.getByRole('tab', { name: '知识库模型' }).click()
  await expect(page.getByRole('tab', { name: '向量模型', exact: true })).toHaveCount(0)
  const configs: { kind: string; id: string }[] = []
  try {
    for (const [kind, label, model] of [['embedding', '向量模型', 'qwen3-embedding-8b'], ['rerank', '重排模型', 'qwen3-reranker-8b']]) {
      await page.getByRole('button', { name: '添加' + label, exact: true }).click()
      const form = page.getByRole('form', { name: '添加' + label })
      await form.getByLabel('显示名称', { exact: true }).fill('测试 ' + label)
      await form.getByLabel('模型 ID', { exact: true }).fill(model!)
      await form.getByLabel('API 地址', { exact: true }).fill('https://mock.invalid/v1')
      await form.getByLabel('API 密钥', { exact: true }).fill('fixture-secret-only')
      await expect(form.getByRole('combobox')).toHaveCount(0)
      const saved = page.waitForResponse(response => response.url().endsWith(`/api/${kind}/configs`) && response.request().method() === 'POST')
      await form.getByRole('button', { name: '保存配置' }).click()
      const response = await saved
      expect(response.status()).toBe(201)
      configs.push({ kind: kind!, id: (await response.json()).id })
      await expect(form).toHaveCount(0)
    }
    await expect(page.getByText('当前使用', { exact: true })).toHaveCount(2)
    await page.getByRole('button', { name: '编辑 测试 向量模型', exact: true }).click()
    const form = page.getByRole('form', { name: '编辑向量模型' })
    await expect(form.getByLabel('API 密钥')).toHaveValue('')
    await form.getByLabel('显示名称').fill('Qwen3 Embedding 8B')
    for (const theme of ['light', 'dark']) {
      await page.evaluate(value => {
        localStorage.setItem('ai-group-theme', value)
        window.dispatchEvent(new StorageEvent('storage', { key: 'ai-group-theme', newValue: value }))
      }, theme)
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      for (const width of [1366, 1024, 390]) {
        await page.setViewportSize({ width, height: 960 })
        await page.screenshot({ path: path.join(artifacts, `knowledge-${theme}-${width}.png`), fullPage: true, animations: 'disabled' })
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      }
    }
    await form.getByRole('button', { name: '保存配置' }).click()
    await expect(form).toHaveCount(0)
    await page.setViewportSize({ width: 1366, height: 960 })
    await page.locator('.knowledge-model-settings').scrollIntoViewIfNeeded()
    for (const close of await page.getByRole('button', { name: '关闭提示', exact: true }).all()) await close.click()
    await page.screenshot({ path: path.join(artifacts, 'knowledge-dark-overview.png'), animations: 'disabled' })
    const listed = await request.get(fixture + '/api/embedding/configs')
    const item = (await listed.json()).items.find((value: { id: string }) => value.id === configs[0]!.id)
    expect(item.has_api_key).toBe(true)
    expect(JSON.stringify(item)).not.toContain('fixture-secret-only')
    expect(item.dimension).toBe(4096)
    expect(errors).toEqual([])
  } finally {
    for (const config of configs) await request.delete(`${fixture}/api/${config.kind}/configs/${config.id}`)
  }
})

test('catalog selections survive filtering and failed batch save; one request adds all models', async ({ page, request }) => {
  await page.route('**/api/models/catalog', route => route.fulfill({ json: { items: [
    { id: 'batch-visual', name: '视觉模型', context_window: 65536, accepts_image: true },
    { id: 'batch-text', name: '文本模型', context_window: 32768, accepts_image: false },
    { id: 'batch-third', name: '第三个模型', context_window: null },
  ] } }))
  let count = 0
  const bodies: Record<string, unknown>[] = []
  await page.route('**/api/models/connections/batch', route => {
    count++
    bodies.push(route.request().postDataJSON())
    return count === 1 ? route.fulfill({ status: 503, json: { detail: '连接暂时不可用，请重试' } }) : route.continue({ url: fixture + '/api/models/connections/batch' })
  })
  await page.goto('/')
  await openSettings(page, '模型配置')
  await page.getByRole('button', { name: '添加模型', exact: true }).click()
  await page.getByRole('button', { name: '自定义', exact: true }).click()
  await page.getByLabel('服务商名称', { exact: true }).fill('批量测试连接')
  await page.getByLabel('API 基础地址', { exact: true }).fill('https://batch.invalid/v1')
  await page.getByLabel('API 密钥', { exact: true }).fill('batch-test-key')
  await page.getByRole('button', { name: '获取模型列表' }).click()
  await page.getByRole('checkbox', { name: '选择 视觉模型', exact: true }).check()
  await expect(page.getByLabel('上下文长度（Token）')).toHaveValue('65536')
  await page.getByLabel('上下文长度（Token）').fill('128001')
  await page.getByLabel('搜索可用模型').fill('文本')
  await page.getByRole('checkbox', { name: '选择 文本模型', exact: true }).check()
  await expect(page.getByText('已选 2 / 50')).toBeVisible()
  await page.getByLabel('搜索可用模型').fill('')
  await expect(page.getByRole('checkbox', { name: '选择 视觉模型', exact: true })).toBeChecked()
  await page.locator('.selected-capabilities summary').click()
  await expect(page.getByRole('checkbox', { name: '视觉模型 支持图片输入' })).toBeChecked()
  await expect(page.getByLabel('视觉模型 上下文长度')).toHaveValue('128001')
  await expect(page.getByLabel('文本模型 上下文长度')).toHaveValue('32768')
  await page.getByLabel('文本模型 上下文长度').fill('128000')
  await page.getByLabel('API 密钥', { exact: true }).fill('batch-test-key-updated')
  await expect(page.getByText('已选 2 / 50')).toBeVisible()
  await expect(page.getByLabel('视觉模型 上下文长度')).toHaveValue('128001')
  await expect(page.getByLabel('文本模型 上下文长度')).toHaveValue('128000')
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 960 })
    await page.screenshot({ path: path.join(artifacts, `batch-${width}.png`), fullPage: true, animations: 'disabled' })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  }
  const save = page.getByRole('button', { name: '添加 2 个模型', exact: true })
  await save.click()
  await expect(page.getByRole('alert')).toContainText('连接暂时不可用')
  await expect(page.getByText('已选 2 / 50')).toBeVisible()
  const saved = page.waitForResponse(response => response.url().endsWith('/connections/batch') && response.status() === 201)
  await save.click()
  const result = await (await saved).json()
  try {
    await expect(page.getByRole('dialog', { name: '连接模型' })).toHaveCount(0)
    expect(result.ids).toHaveLength(2)
    expect(count).toBe(2)
    expect(bodies[1]).toEqual(bodies[0])
    expect(bodies[1]!.api_key).toBe('batch-test-key-updated')
    expect(bodies[1]!.models).toEqual([
      { name: '视觉模型', model_name: 'batch-visual', context_window: 128001, accepts_image: true },
      { name: '文本模型', model_name: 'batch-text', context_window: 128000, accepts_image: false },
    ])
  } finally {
    for (const id of result.ids) await request.delete(`${fixture}/api/models/configs/${id}`)
  }
})
