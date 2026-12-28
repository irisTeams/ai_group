import { expect, test, type Page } from '@playwright/test'
import { longConversation } from './fixtures/longConversation'

async function prepareEditor(page: Page, selection: 'explicit' | 'inherit' | 'empty' | 'missing') {
  const { session, snapshot } = longConversation(1)
  const run = snapshot.runs[0]!
  const projectId = selection === 'inherit' || selection === 'empty' ? 'course-project' : null
  session.phase = 'done'
  run.status = 'done'
  session.is_discussing = false
  session.context = { project_id: projectId, use_memory: false, recall_history: false }
  session.messages![0]!.metadata = { attachments: [
    { id: 'original', name: '预算表.txt', kind: 'document', mime_type: 'text/plain', size: 123 },
  ] }
  run.options = {
    task_intent: 'decision', model_ids: session.model_ids, chief_judge_id: session.model_ids[0],
    web_search: selection === 'explicit',
    ...(selection === 'inherit' ? {} : { knowledge_base_ids: selection === 'empty' ? [] : ['fees'] }),
  }
  run.context_snapshot.knowledge_base_ids = selection === 'empty' ? [] : ['fees']
  const project = { id: projectId, name: '选课', knowledge_base_ids: ['current'], include_personal: false,
    allowed_model_ids: [], allow_web_search: true, profile: { goal: '比较课程' } }
  if (projectId) Object.assign(run.context_snapshot, { project })
  if (selection === 'missing') snapshot.runs = []
  session.timeline = { remaining: 0, research: snapshot }
  const requests: { content: string }[] = []
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (!path.startsWith('/api/')) return route.continue()
    if (path.endsWith('/resend')) {
      requests.push(route.request().postDataJSON())
      return route.fulfill({ status: 503, json: { detail: '模拟重发失败' } })
    }
    if (path === '/api/sessions/') return route.fulfill({ json: { items: [{ ...session, messages: undefined }] } })
    if (path === '/api/sessions/' + session.id) return route.fulfill({ json: session })
    if (path === '/api/research/sessions/' + session.id) return route.fulfill({ json: snapshot })
    if (path === '/api/models/configs') return route.fulfill({ json: {
      items: session.model_ids.map((id, i) => ({ id, name: i ? '研究模型乙' : '研究模型甲', model_name: id,
        enabled: true, has_api_key: true, is_chief_judge: !i, provider_id: 'fixture' })),
    } })
    if (path === '/api/knowledge/bases') return route.fulfill({ json: { items: [
      { id: 'fees', name: '费用说明', enabled: true }, { id: 'current', name: '新学期课表', enabled: true },
    ] } })
    if (path === '/api/projects') return route.fulfill({ json: { items: projectId ? [project] : [] } })
    if (path === '/api/research/settings') return route.fulfill({ json: { ready: true, enabled: true } })
    if (path === '/api/memory/settings') return route.fulfill({ json: { enabled: false } })
    if (path === '/api/attachments/capabilities') return route.fulfill({ json: { groups: [], max_files: 6 } })
    return route.fulfill({ json: { items: [] } })
  })
  await page.goto('/')
  if (projectId) await expect(page.locator('.context-name')).toHaveText('选课')
  await page.locator('.user-message').hover()
  await page.getByRole('button', { name: '编辑消息', exact: true }).click()
  const editor = page.getByRole('form', { name: '编辑最后一条消息' })
  return { requests, editor, input: editor.getByRole('textbox'), send: editor.getByRole('button', { name: '重新发送' }),
    confirm: editor.getByRole('checkbox', { name: /确认按以上范围重新发送/ }) }
}

test('a resend shows original recipients and requires fresh consent when composer settings differ', async ({ page }) => {
  const { requests, editor, input, send, confirm } = await prepareEditor(page, 'explicit')
  await expect(editor).toContainText('研究模型甲（汇总）、研究模型乙')
  await expect(editor).toContainText('联网搜索开启')
  await expect(editor).toContainText('费用说明')
  await expect(editor).toContainText('预算表.txt')
  await expect(send).toBeEnabled()
  await expect(confirm).toHaveCount(0)
  await page.getByRole('switch', { name: '联网搜索' }).click()
  await expect(confirm).not.toBeChecked()
  await expect(send).toBeDisabled()
  await input.press('Control+Enter')
  await expect(input).toBeEnabled()
  await expect(editor).toContainText('联网搜索与当前输入框选择不同')
  await confirm.check()
  await expect(send).toBeEnabled()
  await page.getByRole('button', { name: '选择参考知识库' }).click()
  const picker = page.getByRole('dialog', { name: '参考知识库' })
  await picker.getByRole('button', { name: '清空' }).click()
  await picker.getByRole('button', { name: '不使用知识库' }).click()
  await expect(confirm).not.toBeChecked()
  await page.getByRole('button', { name: '选择模型', exact: true }).click()
  await page.locator('.picker-option').filter({ hasText: '研究模型乙' }).click()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  await expect(editor).toContainText('参与模型、联网搜索、知识库与当前输入框选择不同')
  await expect(editor).toContainText('研究模型乙')
  await expect(editor).toContainText('费用说明')
  await confirm.check()
  await input.fill('请重新核对费用')
  await expect(confirm).not.toBeChecked()
  await expect(send).toBeDisabled()
  expect(requests).toHaveLength(0)
  await confirm.check()
  await input.press('Control+Enter')
  await expect(page.getByText('模拟重发失败')).toBeVisible()
  expect(requests).toHaveLength(1)
  expect(requests[0]!.content).toBe('请重新核对费用')
})

test('inherited project knowledge follows the current project and flags a scope change', async ({ page }) => {
  const { editor, send, confirm } = await prepareEditor(page, 'inherit')
  await expect(editor).toContainText('使用项目当前关联的知识库（新学期课表）')
  await expect(editor).not.toContainText('费用说明')
  await expect(editor).toContainText('项目关联的知识库已变更')
  await expect(send).toBeDisabled()
  await confirm.check()
  await expect(send).toBeEnabled()
})

test('an explicit empty selection remains empty even when the project links other knowledge', async ({ page }) => {
  const { editor, send, confirm } = await prepareEditor(page, 'empty')
  await expect(editor).toContainText('不使用知识库')
  await expect(editor).not.toContainText('新学期课表')
  await expect(confirm).toHaveCount(0)
  await expect(send).toBeEnabled()
})

test('a missing run cannot be resent blindly through a keyboard shortcut', async ({ page }) => {
  const { editor, send, input, requests } = await prepareEditor(page, 'missing')
  await expect(editor.getByRole('alert')).toContainText('无法确认本轮的发送范围')
  await expect(send).toBeDisabled()
  await input.press('Control+Enter')
  await expect(input).toBeEnabled()
  expect(requests).toHaveLength(0)
})
