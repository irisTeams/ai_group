import { expect, test, type Page } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

const model = {
  id: 'chat', name: '模型甲', model_name: 'chat-a', enabled: true, has_api_key: true,
  provider_id: 'primary', api_base: 'https://custom.invalid/v1/', context_window: 8192,
}
const primary = { id: 'primary', name: '常用服务', api_base: 'https://service.invalid/v1' }
const memory = { enabled: true, recall_history: true, suggest_after_run: true }
const offline = { status: 503, json: { detail: '连接暂时不可用' } }

async function workspace(page: Page, tab = 'sessions') {
  const data: Record<string, object> = {
    '/api/models/configs': { items: [model] },
    '/api/models/providers': { items: [primary, { id: 'local', name: 'Ollama', api_base: 'http://localhost:11434' }] },
    '/api/attachments/capabilities': { groups: [] },
    '/api/memory/settings': memory,
    '/api/memory/items': { items: [], core_char_limit: 12000 },
    '/api/knowledge/capabilities': { extensions: ['.txt'], max_bytes: 10000 },
  }
  await page.addInitScript(tab => localStorage.setItem('ai_group_sidebar_tab', tab), tab)
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    return path.startsWith('/api/') ? route.fulfill({ json: data[path] ?? { items: [] } }) : route.continue()
  })
}

test('模型改址不复用旧密钥，修改名称、模型 ID 或末尾斜线仍可直接保存', async ({ page }) => {
  await workspace(page, 'models')
  const bodies: Record<string, string>[] = []
  await page.route('**/api/models/configs/chat', route => {
    bodies.push(route.request().postDataJSON())
    return bodies.length === 1 ? route.fulfill(offline) : route.fulfill({ json: { id: 'chat' } })
  })
  await page.goto('/')
  const edit = page.getByRole('button', { name: '编辑 模型甲' })
  await edit.click()
  const form = page.getByRole('dialog', { name: '编辑模型' })
  const key = form.getByLabel('API 密钥', { exact: true })
  const base = form.getByLabel('API 地址', { exact: true })
  const save = form.getByRole('button', { name: '保存修改' })
  await form.getByLabel('显示名称').fill('新名称')
  await form.getByLabel('模型 ID').fill('chat-b')
  await base.fill('  https://custom.invalid/v1///  ')
  await expect(save).toBeEnabled()
  await save.click()
  await expect(form.getByRole('alert')).toHaveText('连接暂时不可用')
  await expect(page.locator('.toast-error')).toHaveCount(0)
  await expect(form.getByLabel('显示名称')).toHaveValue('新名称')
  expect(bodies[0]).not.toHaveProperty('api_key')
  await base.fill('')
  await expect(save).toBeDisabled()
  await expect(key).toHaveAttribute('required', '')
  await key.fill('temporary-input')
  await base.fill('https://different.invalid/v1')
  await expect(key).toHaveValue('')
  await expect(save).toBeDisabled()
  await key.fill('replacement-input')
  await save.click()
  await expect(form).toBeHidden()
  expect(bodies[1]).toMatchObject({ api_base: 'https://different.invalid/v1', api_key: 'replacement-input' })

  await edit.click()
  await key.fill('another-input')
  await form.getByRole('combobox', { name: '服务商' }).click()
  await page.getByRole('option', { name: 'Ollama', exact: true }).click()
  await expect(key).toHaveValue('')
  await expect(save).toBeEnabled()
  await save.click()
  await expect(form).toBeHidden()
  expect(bodies[2]).toMatchObject({ provider_id: 'local', api_base: '', api_key: '' })
})

test('留空与填写默认地址等价，路径改变才需要替换密钥', async ({ page }) => {
  await workspace(page, 'models')
  await page.route('**/api/models/configs', route => route.fulfill({ json: { items: [{ ...model, api_base: '' }] } }))
  await page.goto('/')
  await page.getByRole('button', { name: '编辑 模型甲' }).click()
  const base = page.getByLabel('API 地址')
  const save = page.getByRole('button', { name: '保存修改' })
  await base.fill(primary.api_base + '/')
  await expect(save).toBeEnabled()
  await base.fill(primary.api_base + '/different')
  await expect(save).toBeDisabled()
  await base.fill('')
  await expect(save).toBeEnabled()
})

test('聊天记录、模型及知识库读取失败可分别重试，草稿和输入框位置不变', async ({ page }) => {
  await workspace(page)
  let sessions = 0, models = 0, collections = 0
  await page.route('**/api/sessions/', route => ++sessions === 1 ? route.fulfill(offline) :
    route.fulfill({ json: { items: [{ id: 'saved', title: '上次讨论', updated_at: '2026-01-01', preview: '' }] } }))
  await page.route('**/api/models/configs', route => ++models === 1 ? route.fulfill(offline) : route.fallback())
  await page.route('**/api/knowledge/bases', route => ++collections === 1 ? route.fulfill(offline) :
    route.fulfill({ json: { items: [{ id: 'kb', name: '项目资料', doc_count: 2, enabled: true }] } }))
  await page.goto('/')
  const draft = page.getByRole('textbox', { name: '消息', exact: true })
  await draft.fill('保留这段草稿')
  await expect(page.locator('.toast-error')).toHaveCount(0)
  const top = await draft.evaluate(el => el.getBoundingClientRect().top)
  await page.getByRole('button', { name: '重新加载聊天记录' }).click()
  await expect(page.locator('.session-open')).toHaveText('上次讨论')
  await page.getByRole('button', { name: '重新加载模型' }).click()
  await expect(page.getByRole('button', { name: '发送消息' })).toBeEnabled()
  await page.getByRole('button', { name: '选择参考知识库' }).click()
  const dialog = page.getByRole('dialog', { name: '参考知识库' })
  await expect(dialog.getByRole('alert')).toHaveText('知识库加载失败')
  await dialog.getByRole('button', { name: '重新加载知识库' }).click()
  await expect(dialog.getByRole('checkbox')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(draft).toHaveValue('保留这段草稿')
  expect(Math.abs((await draft.evaluate(el => el.getBoundingClientRect().top)) - top)).toBeLessThanOrEqual(1)
  expect([sessions, models, collections]).toEqual([2, 2, 2])
})

test('会话设置只重试缺失的数据，偏好恢复后移除错误', async ({ page }) => {
  await workspace(page)
  let reads = 0, projects = 0
  await page.route('**/api/memory/settings', route => ++reads === 1 ? route.fulfill(offline) : route.fallback())
  await page.route('**/api/projects', route => { projects++; return route.fallback() })
  await page.goto('/')
  const summary = page.locator('.project-context-bar summary')
  await expect(summary).toContainText('记忆偏好读取失败')
  await summary.click()
  const panel = page.getByRole('dialog', { name: '会话上下文' })
  await panel.getByRole('button', { name: '重试' }).click()
  await expect(summary).toContainText('个人记忆已开启')
  await expect(panel.getByRole('alert')).toHaveCount(0)
  expect([reads, projects]).toEqual([2, 1])
})

test('读取记忆偏好失败时重试偏好，不重复请求记忆列表', async ({ page }) => {
  await workspace(page, 'projects')
  let preferences = 0, list = 0
  await page.route('**/api/memory/settings', route => ++preferences === 1 ? route.fulfill(offline) : route.fallback())
  await page.route('**/api/memory/items**', route => { list++; return route.fallback() })
  await page.goto('/')
  await expect(page.locator('.extract-row')).toContainText('记忆偏好读取失败')
  await page.getByRole('button', { name: '重新读取偏好' }).click()
  await expect(page.locator('.extract-row')).toContainText('打开独立会话后可提取')
  expect([preferences, list]).toEqual([2, 1])
})

test('删除会话失败后按钮可重试，重命名失败只在编辑框中提示', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.snapshot.runs[0]!.status = 'done'
  await page.goto('/')
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  let deletes = 0
  await page.route('**/api/sessions/performance-session', route => {
    if (route.request().method() === 'PUT') return route.fulfill(offline)
    if (route.request().method() === 'DELETE') return ++deletes === 1 ? route.fulfill(offline) : route.fulfill({ json: {} })
    return route.fallback()
  })
  await page.getByRole('button', { name: '修改会话标题' }).click()
  const editor = page.getByRole('form', { name: '编辑会话标题' })
  await editor.getByRole('textbox').fill('新标题')
  await editor.getByRole('button', { name: '保存会话标题' }).click()
  await expect(editor.getByRole('alert')).toBeVisible()
  await expect(editor.getByRole('textbox')).toHaveValue('新标题')
  await expect(page.locator('.toast-error')).toHaveCount(0)
  await editor.getByRole('button', { name: '取消修改标题' }).click()
  await page.locator('.session-item').hover()
  await page.getByRole('button', { name: '删除 ' + data.session.title }).click()
  const confirm = page.getByRole('dialog', { name: '删除会话？' })
  await confirm.getByRole('button', { name: '删除会话' }).click()
  await expect(confirm.getByRole('alert')).toHaveText('连接暂时不可用')
  await expect(page.locator('.toast-error')).toHaveCount(0)
  await expect(page.locator('.conversation-round')).toHaveCount(1)
  await page.route('**/api/sessions/', route => route.fulfill({ json: { items: [] } }))
  await confirm.getByRole('button', { name: '删除会话' }).click()
  await expect(confirm).toBeHidden()
  await expect(page.locator('.session-item')).toHaveCount(0)
  expect(deletes).toBe(2)
})

test('预览更多文档正文失败后保留前文，并从同一处继续', async ({ page }) => {
  const { session } = await installLongConversation(page, 1)
  session.is_discussing = false
  session.messages![0]!.metadata!.attachments = [
    { id: 'note', name: '项目说明.txt', kind: 'document', size: 40, mime_type: 'text/plain' },
  ]
  const offsets: number[] = []
  await page.route('**/api/attachments/note?*', route => {
    offsets.push(Number(new URL(route.request().url()).searchParams.get('offset')))
    if (offsets.length === 2) return route.fulfill(offline)
    return route.fulfill({ json: offsets.length === 1 ? { text: '第一段', next_offset: 3 } : { text: '第二段', next_offset: null } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '预览 项目说明.txt' }).click()
  const preview = page.getByRole('dialog', { name: '项目说明.txt' })
  await preview.getByRole('button', { name: '继续预览正文' }).click()
  await expect(preview.getByRole('alert')).toHaveText('连接暂时不可用')
  await expect(preview.locator('pre')).toHaveText('第一段')
  await preview.getByRole('button', { name: '重试预览' }).click()
  await expect(preview.locator('pre')).toHaveText('第一段第二段')
  await expect(preview.getByRole('alert')).toHaveCount(0)
  expect(offsets).toEqual([0, 3, 3])
})

test('文档处理失败的重试重新处理该文档，不用列表刷新掩盖错误', async ({ page }) => {
  await workspace(page, 'knowledge')
  await page.route('**/api/knowledge/bases', route => route.fulfill({ json: { items: [
    { id: 'kb', name: '项目资料', doc_count: 1, chunk_count: 1, enabled: true },
  ] } }))
  let processing = 0
  const file = { id: 'notes', filename: '说明.txt', file_size: 1000, version: 1, chunk_count: 1,
    stage: 'ready', status: '已索引', can_retry: true, metadata: {}, embedding: { method: '关键词' } }
  await page.route('**/api/knowledge/bases/kb/documents', route => route.fulfill({ json: { items: [file] } }))
  await page.route('**/api/knowledge/bases/kb/documents/notes/retry', route =>
    ++processing === 1 ? route.fulfill(offline) : route.fulfill({ json: {} }))
  await page.goto('/')
  await page.getByRole('button', { name: '项目资料', exact: true }).click()
  const row = page.locator('.document-row')
  await row.getByRole('button', { name: '重新处理' }).click()
  await expect(row.getByRole('alert')).toHaveText('连接暂时不可用')
  await row.getByRole('button', { name: '重试' }).click()
  await expect(row.getByRole('button', { name: '重新处理' })).toBeEnabled()
  await expect(row.getByRole('alert')).toHaveCount(0)
  expect(processing).toBe(2)
})

test('终态空回答不再显示等待文案，重复的错误原因只展示一次', async ({ page }) => {
  const { session, snapshot } = await installLongConversation(page, 1)
  session.is_discussing = false
  session.phase = 'failed'
  snapshot.runs[0]!.status = 'failed'
  const proposal = session.messages![1]!
  proposal.content = ''
  proposal.metadata!.status = 'cancelled'
  const answer = session.messages!.at(-1)!
  answer.content = '请更新服务密钥。'
  answer.metadata = { ...answer.metadata, status: 'failed', error: answer.content, error_code: 'authentication' }
  await page.goto('/')
  await expect(page.locator('.proposal-workbench').getByRole('status')).toContainText('已停止')
  await expect(page.locator('.proposal-body')).toHaveText('')
  const final = page.locator('.final-answer')
  await expect(final).toContainText('密钥无效')
  await expect(final.getByText(answer.content, { exact: true })).toHaveCount(1)
})
