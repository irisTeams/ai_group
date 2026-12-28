import { expect, test, type Page } from '@playwright/test'

// Hold a response until the intermediate frame has actually been inspected.
function pauseResponse() {
  let release!: () => void
  const ready = new Promise<void>(resolve => { release = resolve })
  return { ready, release }
}

const doc = { id: 'manual', filename: '手册.md', file_size: 10000, status: '已索引', stage: 'ready',
  version: 4, chunk_count: 60, metadata: {}, embedding: { method: '关键词' } }
const models = Array.from({ length: 12 }, (_, index) => ({
  id: 'model-' + index, provider_id: 'local', name: '模型 ' + index, model_name: 'demo-' + index,
  enabled: true, context_window: 32768, is_chief_judge: index === 0, has_api_key: true, sort_order: index,
}))
const projects = ['甲', '乙'].map((name, index) => ({
  id: 'p' + index, name: name + '项目', version: 1, updated_at: '2026-01-01', allowed_model_ids: [],
  knowledge_base_ids: [], profile: { goal: '项目目标' },
}))

async function mockWorkspace(page: Page, section: string) {
  const responses: Record<string, object> = {
    '/api/models/configs': { items: models },
    '/api/models/providers': { items: [{ id: 'local', name: '本地', api_base: 'https://mock.invalid' }] },
    '/api/knowledge/bases': { items: [{ id: 'kb', name: '本地资料', doc_count: 1, chunk_count: 60, enabled: true }] },
    '/api/attachments/capabilities': { groups: [] },
    '/api/knowledge/capabilities': { extensions: ['.md'], max_bytes: 10485760 },
    '/api/knowledge/bases/kb/documents': { items: [doc] },
    '/api/projects': { items: projects },
    '/api/memory/settings': { enabled: true },
    '/api/memory/items': { items: [], core_char_limit: 2000 },
  }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!path.startsWith('/api/')) return route.continue()
    return route.fulfill({ json: responses[path] || { items: [] } })
  })
  await page.addInitScript(tab => localStorage.setItem('ai_group_sidebar_tab', tab), section)
}

async function openDocuments(page: Page) {
  await page.goto('/')
  await page.getByRole('button', { name: '本地资料', exact: true }).click()
  await expect(page.getByRole('button', { name: '查看原文' })).toBeVisible()
}

test('preview keeps page geometry, position and version until the requested page is ready', async ({ page }) => {
  await mockWorkspace(page, 'knowledge')
  await page.setViewportSize({ width: 320, height: 580 })
  await page.addInitScript(() => localStorage.setItem('ai-group-text-size', 'large'))
  const pause = pauseResponse()
  const versions: (string | null)[] = []
  let failOnce = true
  await page.route('**/manual/chunks?*', async route => {
    const params = new URL(route.request().url()).searchParams
    const target = Number(params.get('page'))
    versions.push(params.get('expected_version'))
    if (target === 2 && failOnce) {
      failOnce = false
      await pause.ready
      return route.fulfill({ status: 503, json: { detail: '暂时不可用' } })
    }
    if (target === 3) return route.fulfill({ status: 409, json: { detail: '原文版本已变化' } })
    const items = Array.from({ length: 20 }, (_, order) => ({
      id: target + '-' + order, order, position: { index_version: 4 }, content: '原文页 ' + target,
    }))
    return route.fulfill({ json: { items, total: 60 } })
  })
  await openDocuments(page)
  await page.getByRole('button', { name: '查看原文' }).click()
  const dialog = page.getByRole('dialog', { name: '文档原文：手册.md' })
  const content = dialog.locator('.preview-content')
  const next = dialog.getByRole('button', { name: '下一页' })
  await expect(content.locator('article')).toHaveCount(20)
  await dialog.evaluate(async el => {
    await document.fonts.ready
    await Promise.all(el.getAnimations().map(animation => animation.finished))
  })
  const top = await content.evaluate(el => { el.scrollTop = 180; return el.scrollTop })
  const height = await dialog.evaluate(el => el.getBoundingClientRect().height)
  const buttonY = await next.evaluate(el => el.getBoundingClientRect().top)
  await next.click()
  await expect(content).toHaveAttribute('aria-busy', 'true')
  await expect(content.locator('article')).toHaveCount(20)
  expect(await dialog.evaluate(el => el.getBoundingClientRect().height)).toBe(height)
  expect(await next.evaluate(el => el.getBoundingClientRect().top)).toBe(buttonY)
  pause.release()
  await expect(dialog.getByRole('alert')).toContainText('暂时不可用')
  await expect(dialog.locator('footer')).toContainText('1 / 3')
  expect(await content.evaluate(el => el.scrollTop)).toBe(top)
  await dialog.getByRole('button', { name: '重试' }).click()
  await expect(content).toContainText('原文页 2')
  await expect(dialog.locator('footer')).toContainText('2 / 3')
  expect(await content.evaluate(el => el.scrollTop)).toBe(0)
  await next.click()
  await expect(dialog.getByRole('alert')).toContainText('原文版本已变化')
  await expect(content.locator('article')).toHaveCount(0)
  expect(versions).toEqual(['4', '4', '4', '4'])
})

test('same document search keeps results while refreshing and deletion invalidates late replies', async ({ page }) => {
  await mockWorkspace(page, 'knowledge')
  const repeated = pauseResponse()
  const late = pauseResponse()
  let requests = 0
  let removed = false
  await page.route('**/kb/documents', route => route.fulfill({ json: { items: removed ? [] : [doc] } }))
  await page.route('**/kb/documents/manual', route => {
    removed = true
    return route.fulfill({ json: {} })
  })
  await page.route('**/api/search/', async route => {
    const id = ++requests
    if (id === 2) await repeated.ready
    if (id === 3) await late.ready
    const chunk = { doc_id: doc.id, docnm_kwd: doc.filename, chunk_id: 'chunk', chunk_order: 0,
      index_version: 4, position: {}, content_with_weight: '摘录 ' + id }
    return route.fulfill({ json: { total: 1, chunks: [chunk], method: 'keyword', warnings: [] } })
  })
  await openDocuments(page)
  const input = page.getByLabel('文档检索问题')
  const button = page.getByRole('button', { name: '搜索', exact: true })
  const result = page.locator('.retrieval-results')
  await input.fill('上线条件')
  await button.click()
  await expect(result).toContainText('摘录 1')
  await button.click()
  await expect(page.locator('.retrieval-test')).toHaveAttribute('aria-busy', 'true')
  await expect(result).toContainText('摘录 1')
  repeated.release()
  await expect(result).toContainText('摘录 2')
  await input.fill('维护成本')
  await expect(result).toHaveCount(0)
  await button.click()
  await page.getByRole('button', { name: '删除文档 手册.md' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '删除文档' }).click()
  await expect(page.locator('.document-row')).toHaveCount(0)
  late.release()
  await expect(page.locator('.retrieval-test')).toHaveAttribute('aria-busy', 'false')
  await expect(result).toHaveCount(0)
})

test('decisions stay visible after save and history refresh is scoped to the project and query', async ({ page }) => {
  await mockWorkspace(page, 'projects')
  const decisions = pauseResponse()
  const repeated = pauseResponse()
  const late = pauseResponse()
  let historyRequests = 0
  let record = { id: 'decision', title: '测试计划', project_id: 'p0', status: 'active', version: 1,
    milestones: [], sources: [], choice: '先做小规模验证', rationale: '' }
  await page.route('**/p0/decisions/decision', route => {
    record = { ...record, choice: route.request().postDataJSON().choice, version: 2 }
    return route.fulfill({ json: record })
  })
  await page.route('**/p0/decisions', async route => {
    if (record.version === 2) await decisions.ready
    return route.fulfill({ json: { items: [record] } })
  })
  await page.route('**/p0/history?*', async route => {
    const id = ++historyRequests
    if (id === 2) await repeated.ready
    if (id === 3) await late.ready
    return route.fulfill({ json: { items: [{ message_id: 'hit', role: 'user', round: 1,
      created_at: '2026-01-01', content: '甲项目检索结果 ' + id }] } })
  })
  await page.goto('/')
  const switcher = page.getByRole('combobox', { name: '选择项目' })
  await switcher.click()
  await page.getByRole('option', { name: /甲项目/ }).click()
  await page.getByRole('tab', { name: '决策与计划' }).click()
  await page.getByRole('button', { name: '编辑决策' }).click()
  await page.getByLabel('最终选择').fill('先做封闭测试')
  await page.getByRole('button', { name: '保存决策' }).click()
  await expect(page.locator('.decisions-board [aria-busy=true] .decision-item')).toContainText('先做封闭测试')
  decisions.release()
  await expect(page.locator('.decisions-board [aria-busy=false] .decision-item')).toContainText('先做封闭测试')

  const tab = page.getByRole('tab', { name: '历史对话' })
  await tab.click()
  const query = page.getByLabel('历史检索词')
  const search = page.getByRole('button', { name: '搜索', exact: true })
  const hit = page.locator('.history-hit')
  await query.fill('首次验证')
  await search.click()
  await expect(hit).toContainText('甲项目检索结果 1')
  await search.click()
  await expect(page.getByRole('button', { name: '搜索中…' })).toBeVisible()
  await expect(hit).toContainText('甲项目检索结果 1')
  repeated.release()
  await expect(hit).toContainText('甲项目检索结果 2')
  await query.fill('新的关键词')
  await expect(hit).toHaveCount(0)
  const response = page.waitForResponse(result => result.url().includes('/p0/history?'))
  await search.click()
  await switcher.click()
  await page.getByRole('option', { name: /乙项目/ }).click()
  await tab.click()
  late.release()
  await (await response).finished()
  await expect(query).toHaveValue('')
  await expect(hit).toHaveCount(0)
})

test('model editing restores focus and a pending knowledge toggle keeps other controls steady', async ({ page }) => {
  await mockWorkspace(page, 'models')
  const pause = pauseResponse()
  const configs = ['甲', '乙'].map((name, index) => ({
    id: 'e' + index, name: name + '向量模型', model_name: 'sample', dimension: 1024,
    enabled: true, is_default: index === 0, api_base: 'https://mock.invalid',
  }))
  await page.route('**/embedding/configs', route => route.fulfill({ json: { items: configs } }))
  const rerankers = Array.from({ length: 6 }, (_, index) => ({
    ...configs[0], id: 'r' + index, name: '重排模型 ' + index, is_default: index === 0,
  }))
  await page.route('**/rerank/configs', route => route.fulfill({ json: { items: rerankers } }))
  await page.route('**/embedding/configs/e1/toggle', async route => {
    await pause.ready
    configs[1]!.enabled = false
    return route.fulfill({ json: configs[1] })
  })
  await page.goto('/')
  const trigger = page.getByRole('button', { name: '编辑 模型 11', exact: true })
  await trigger.scrollIntoViewIfNeeded()
  const panel = page.locator('#model-config-panel')
  const before = await panel.evaluate(el => el.scrollTop)
  await trigger.click()
  await expect(page.getByLabel('显示名称')).toBeFocused()
  await expect(page.getByLabel('显示名称')).toBeInViewport()
  expect(await panel.evaluate(el => el.scrollTop)).toBe(before)
  await page.getByRole('dialog', { name: '编辑模型' }).getByRole('button', { name: '取消' }).click()
  await expect(trigger).toBeFocused()
  await expect(trigger).toBeInViewport()
  expect(await panel.evaluate(el => el.scrollTop)).toBe(before)
  await page.getByRole('tab', { name: '知识库模型' }).click()
  const toggle = page.getByRole('switch', { name: '启用 乙向量模型' })
  const sibling = page.getByRole('button', { name: '编辑 甲向量模型' })
  await toggle.click()
  await expect(sibling).toBeEnabled()
  await expect(sibling).toHaveCSS('opacity', '1')
  await expect(page.locator('.knowledge-model-list [aria-busy=true]')).toHaveCount(1)
  pause.release()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await expect(sibling).toBeEnabled()
  const deepEdit = page.getByRole('button', { name: '编辑 重排模型 5' })
  await deepEdit.click()
  await expect(page.getByLabel('显示名称')).toBeInViewport()
  await expect(page.getByLabel('显示名称')).toBeFocused()
  await page.getByRole('button', { name: '取消', exact: true }).click()
  await expect(deepEdit).toBeInViewport()
  await expect(deepEdit).toBeFocused()
})

test('adding and editing model limits accepts arbitrary integers and clearing an override restores automatic sizing', async ({ page }) => {
  await mockWorkspace(page, 'models')
  const attempts: (number | null)[] = []
  await page.route('**/api/models/configs/model-11', route => {
    attempts.push(route.request().postDataJSON().context_window)
    return attempts.length === 1
      ? route.fulfill({ status: 503, json: { detail: '服务暂时不可用' } })
      : route.fulfill({ json: { id: 'model-11' } })
  })
  const created: Record<string, unknown>[] = []
  await page.route('**/api/models/connections/batch', route => {
    created.push(...route.request().postDataJSON().models)
    return route.fulfill({ status: 201, json: { ids: ['new-model'], skipped_ids: [] } })
  })
  await page.goto('/')
  const edit = page.getByRole('button', { name: '编辑 模型 11', exact: true })
  await edit.click()
  const size = page.getByLabel('上下文长度（Token）', { exact: true })
  const submit = page.getByRole('button', { name: '保存修改' })
  await size.fill('1023')
  await submit.click()
  expect(attempts).toHaveLength(0)
  await size.fill('128001')
  await submit.click()
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('服务暂时不可用')
  await expect(size).toHaveValue('128001')
  await submit.click()
  await expect(edit).toBeFocused()
  await edit.click()
  await size.fill('')
  await submit.click()
  await expect(edit).toBeFocused()
  expect(attempts).toEqual([128001, 128001, null])

  for (const value of ['', '128000']) {
    await page.getByRole('button', { name: '添加模型', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: '连接模型' })
    await dialog.getByLabel('API 密钥', { exact: true }).fill('test-placeholder')
    await dialog.getByLabel('模型 ID', { exact: true }).fill('test-model-' + value)
    await expect(size).toHaveValue('')
    if (value) await size.fill(value)
    await dialog.getByRole('button', { name: '添加模型', exact: true }).click()
    await expect(dialog).toBeHidden()
  }
  expect(created[0]).not.toHaveProperty('context_window')
  expect(created[1]!.context_window).toBe(128000)
})

test('a failed knowledge model request can be retried without hiding the other group', async ({ page }) => {
  await mockWorkspace(page, 'models')
  let requests = 0
  await page.route('**/api/embedding/configs', route => ++requests === 1
    ? route.fulfill({ status: 500, json: { detail: '语义搜索加载失败' } })
    : route.fulfill({ json: { items: [] } }))
  await page.route('**/api/rerank/configs', route => route.fulfill({ json: { items: [
    { id: 'rank', name: '排序服务', enabled: true, model_name: 'rank-1', api_base: 'https://mock.invalid' },
  ] } }))
  await page.goto('/')
  await page.getByRole('tab', { name: '知识库模型' }).click()
  const other = page.getByRole('button', { name: '编辑 排序服务' })
  await expect(other).toBeEnabled()
  await page.getByRole('alert').getByRole('button', { name: '重试' }).click()
  await expect(page.getByText('当前按关键词搜索')).toBeVisible()
  await expect(other).toBeEnabled()
})

test('creating a library leaves the open document manager and its query in place on cancel', async ({ page }) => {
  await mockWorkspace(page, 'knowledge')
  await openDocuments(page)
  const query = page.getByLabel('文档检索问题')
  await query.fill('资料来源')
  const add = page.getByRole('button', { name: '添加知识库', exact: true })
  const manager = page.locator('.document-manager')
  const position = await manager.evaluate(el => [el.scrollTop, el.getBoundingClientRect().top])
  await add.click()
  await expect(page.getByRole('dialog', { name: '创建知识库' })).toBeVisible()
  await expect(page.getByLabel('名称', { exact: true })).toBeFocused()
  expect(await manager.evaluate(el => [el.scrollTop, el.getBoundingClientRect().top])).toEqual(position)
  await page.keyboard.press('Escape')
  await expect(add).toBeFocused()
  await expect(query).toHaveValue('资料来源')
  await expect(manager).toBeVisible()
})

test('upload retries failed formats, accepts multiple files and allows reselection of a corrected file', async ({ page }) => {
  await mockWorkspace(page, 'knowledge')
  let reads = 0
  await page.route('**/api/knowledge/capabilities', route => ++reads === 1
    ? route.fulfill({ status: 503, json: { detail: '暂时不可用' } })
    : route.fulfill({ json: { extensions: ['.md'], max_bytes: 1048576 } }))
  let uploads = 0
  await page.route('**/kb/upload', route => {
    uploads++
    return uploads === 1 ? route.fulfill({ status: 500, json: { detail: '上传失败' } })
      : route.fulfill({ status: 202, json: { doc_id: 'upload-' + uploads } })
  })
  await openDocuments(page)
  await page.getByRole('alert').getByRole('button', { name: '重试' }).click()
  const input = page.getByLabel('选择上传文档')
  const valid = { name: '第一份.md', mimeType: 'text/markdown', buffer: Buffer.from('示例') }
  await input.setInputFiles([
    { ...valid, name: '空白.md', buffer: Buffer.alloc(0) }, valid, { ...valid, name: '第二份.md' },
  ])
  const error = page.locator('.upload-error')
  await expect(error).toContainText('空白.md')
  await expect(error).toContainText('上传失败')
  expect(uploads).toBe(2)
  await expect(page.locator('.upload-zone')).toBeEnabled()
  await expect(input).toHaveValue('')
  await input.setInputFiles(valid)
  await expect(page.locator('.upload-zone')).toBeEnabled()
  await expect(error).toBeHidden()
  expect(uploads).toBe(3)
})
