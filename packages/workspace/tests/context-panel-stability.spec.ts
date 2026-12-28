import { expect, test, type Page } from '@playwright/test'
import { longConversation } from './fixtures/longConversation'

async function openChat(page: Page, history: boolean, projectId: string | null = 'project') {
  const { session, snapshot } = longConversation(2)
  session.is_discussing = false
  session.phase = 'done'
  session.context = { project_id: projectId, use_memory: true, recall_history: true }
  snapshot.runs.at(-1)!.status = 'done'
  const project = {
    id: 'project', name: '迁移方案', profile: { goal: '迁移计划' }, archived: false,
    allow_web_search: false, include_personal: true, knowledge_base_ids: [], allowed_model_ids: [],
  }
  const responses: Record<string, unknown> = {
    '/api/models/providers': { items: [{ id: 'test', name: '模拟服务' }] },
    '/api/models/configs': { items: session.model_ids.map((id, index) => ({
      id, name: '模型 ' + index, model_name: id, provider_id: 'test', enabled: true, has_api_key: true, is_chief_judge: index === 0,
    })) },
    '/api/sessions/': { items: history ? [{ ...session, messages: undefined }] : [] },
    ['/api/sessions/' + session.id]: session,
    ['/api/research/sessions/' + session.id]: snapshot,
    '/api/projects': { items: [project, { ...project, id: 'archived', name: '旧项目', archived: true }] },
    '/api/attachments/capabilities': { groups: [] },
    '/api/memory/settings': { enabled: true, suggest_after_run: true, recall_history: true },
  }
  let fail = true
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/sessions/' + session.id + '/context') {
      if (request.method() === 'PUT') {
        if (fail) {
          fail = false
          return route.fulfill({ status: 503, json: { detail: '未能保存，请重试' } })
        }
        session.context = { ...session.context, ...request.postDataJSON() }
      }
      return route.fulfill({ json: session.context })
    }
    return route.fulfill({ json: responses[path] ?? { items: [] } })
  })
  await page.goto('/')
  await expect(page.locator('.project-context-bar summary')).toContainText(history && projectId ? project.name : '独立会话')
  if (history) {
    await page.locator('.conversation-round').first().waitFor()
    await page.locator('.messages-scroll').evaluate(el => { el.scrollTop = 240 })
  }
  await page.evaluate(() => document.fonts.ready)
}

async function layout(page: Page) {
  return page.evaluate(async () => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    const selectors = '.chat-area, .task-choices, .project-context-bar, .messages-scroll, .conversation-round, #message-input'
    return Array.from(document.querySelectorAll(selectors), el => {
      const rect = el.getBoundingClientRect()
      return [el.className, rect.top, rect.height, el.scrollTop]
    })
  })
}

for (const history of [true, false]) {
  test((history ? '历史会话' : '新建会话') + '的设置浮层不推移正文，支持嵌套 Esc 和点击外部关闭', async ({ page }) => {
    await openChat(page, history)
    const trigger = page.locator('.project-context-bar summary')
    const panel = page.locator('.project-context-bar [role="dialog"]')
    const choice = panel.getByRole('combobox').first()
    for (const [width, height] of [[1366, 900], [320, 580]]) {
      await page.setViewportSize({ width, height })
      const collapse = page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true })
      if (width < 768 && await collapse.isVisible()) await collapse.click()
      await trigger.scrollIntoViewIfNeeded()
      const before = await layout(page)
      await trigger.click()
      await expect(panel).toBeFocused()
      await expect(trigger).toHaveCSS('list-style-type', 'none')
      await expect(panel).toHaveCSS('position', 'fixed')
      await expect(panel).toBeInViewport({ ratio: 1 })
      expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
      expect(await layout(page)).toEqual(before)
      await choice.click()
      await expect(panel.getByRole('listbox')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(panel.getByRole('listbox')).toBeHidden()
      await expect(panel).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(trigger).toBeFocused()
      await expect(panel).toBeHidden()
      expect(await layout(page)).toEqual(before)
      await trigger.press('Enter')
      await expect(panel).toBeVisible()
      await page.mouse.click(5, 5)
      await expect(panel).toBeHidden()
      expect(await layout(page)).toEqual(before)
    }
  })
}

test('新会话可选择在用项目并沿用项目的联网限制', async ({ page }) => {
  await openChat(page, false)
  await page.locator('.project-context-bar summary').click()
  const panel = page.locator('.project-context-bar [role="dialog"]')
  const recall = panel.getByRole('checkbox').last()
  await expect(recall).toBeDisabled()
  await panel.getByRole('combobox').click()
  await expect(panel.getByRole('option')).toHaveCount(2)
  await panel.getByRole('option', { name: /迁移方案/ }).click()
  await expect(recall).toBeChecked()
  await expect(page.locator('.web-search-toggle')).toBeDisabled()
})

test('历史会话锁定项目，保存记忆失败时恢复选项并可直接重试', async ({ page }) => {
  await openChat(page, true)
  await page.locator('.project-context-bar summary').click()
  const panel = page.locator('.project-context-bar [role="dialog"]')
  await expect(panel.getByRole('combobox').last()).toBeDisabled()
  const memory = panel.getByRole('checkbox').first()
  const recall = panel.getByRole('checkbox').last()
  const before = await layout(page)
  await memory.click()
  await expect(panel.getByRole('alert')).toContainText('未能保存')
  await expect(memory).toBeChecked()
  await expect(recall).toBeEnabled()
  await expect(memory).toBeFocused()
  await memory.uncheck()
  await expect(panel.getByRole('alert')).toBeHidden()
  await expect(recall).toBeDisabled()
  await expect(memory).not.toBeChecked()
  expect(await layout(page)).toEqual(before)
  await page.locator('#message-input').click()
  await expect(panel).toBeHidden()
  await expect(page.locator('#message-input')).toBeFocused()
})

test('另一端关闭会话记忆后，调整检索不覆盖记忆状态，窗口聚焦后同步', async ({ page }) => {
  await openChat(page, true)
  const server = { project_id: 'project', use_memory: false, recall_history: true }
  const writes: unknown[] = []
  await page.route('**/api/sessions/performance-session/context', route => {
    if (route.request().method() === 'PUT') {
      const patch = route.request().postDataJSON()
      writes.push(patch)
      Object.assign(server, patch)
    }
    return route.fulfill({ json: server })
  })
  await page.locator('.project-context-bar summary').click()
  const memory = page.getByRole('checkbox', { name: '使用记忆和决策' })
  const recall = page.getByRole('checkbox', { name: '查找相关项目对话' })
  await expect(memory).toBeChecked()
  await recall.uncheck()
  await expect(memory).not.toBeChecked()
  await expect(recall).toBeDisabled()
  expect(writes).toEqual([{ recall_history: false }])
  expect(server.use_memory).toBe(false)
  server.use_memory = true
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(memory).toBeChecked()
  await expect(recall).toBeEnabled()
  await expect(recall).not.toBeChecked()
  expect(writes).toHaveLength(1)
})

test('聚焦时发出的旧读取不能撤销刚保存的会话记忆修改', async ({ page }) => {
  await openChat(page, true)
  const endpoint = '/api/sessions/performance-session/context'
  const server = { project_id: 'project', use_memory: true, recall_history: true }
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route(url => url.pathname === endpoint, async route => {
    if (route.request().method() === 'PUT') {
      Object.assign(server, route.request().postDataJSON())
      return route.fulfill({ json: server })
    }
    const previous = { ...server }
    await gate
    return route.fulfill({ json: previous })
  })
  await page.locator('.project-context-bar summary').click()
  const memory = page.getByRole('checkbox', { name: '使用记忆和决策' })
  const started = page.waitForRequest(req => new URL(req.url()).pathname === endpoint && req.method() === 'GET')
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  const request = await started
  try {
    await memory.uncheck()
    await expect(memory).toBeEnabled()
    expect(server.use_memory).toBe(false)
  } finally { release() }
  await (await request.response())?.finished()
  await layout(page)
  await expect(memory).not.toBeChecked()
})

async function inspectSend(page: Page) {
  const endpoints = ['/api/chat/send', '/api/discussion/start']
  await page.route(url => endpoints.includes(url.pathname), route =>
    route.fulfill({ status: 503, json: { detail: '仅检查本轮请求' } }))
  const pending = page.waitForRequest(req => endpoints.includes(new URL(req.url()).pathname))
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  const request = await pending
  return { path: new URL(request.url()).pathname, body: request.postDataJSON() }
}

test('独立历史会话不能关联项目，切换调研和快速回答同步更新联网与模型', async ({ page }) => {
  await openChat(page, true, null)
  const draft = page.getByLabel('消息', { exact: true })
  await draft.fill('请简短回答')
  const before = await layout(page)
  await page.locator('.project-context-bar summary').click()
  const project = page.getByRole('combobox', { name: '所属项目' })
  await expect(project).toBeDisabled()
  await expect(project).toHaveText('独立会话')
  const task = page.getByRole('combobox', { name: '任务目标' })
  const web = page.getByRole('switch', { name: '联网搜索' })
  await task.click()
  await expect(page.getByRole('option', { name: '资料调研' })).toBeVisible()
  await expect(page.getByRole('option', { name: '项目规划' })).toHaveCount(0)
  await page.getByRole('option', { name: '资料调研' }).click()
  await expect(web).toHaveAttribute('aria-checked', 'true')
  await task.click()
  await page.getByRole('option', { name: '快速回答' }).click()
  await expect(web).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: '对话模式：单模型聊天' })).toBeVisible()
  await expect(draft).toHaveValue('请简短回答')
  expect(await layout(page)).toEqual(before)
  const { path, body } = await inspectSend(page)
  expect(path).toBe('/api/chat/send')
  expect(body).toMatchObject({ task_intent: 'quick', model_id: 'fixture-model-0', web_search: false })
})

test('手动调整历史会话的对话模式和联网后，重新打开设置保留本轮选择', async ({ page }) => {
  await openChat(page, true, null)
  const trigger = page.locator('.project-context-bar summary')
  const task = page.getByRole('combobox', { name: '任务目标' })
  await trigger.click()
  await task.click()
  await page.getByRole('option', { name: '快速回答' }).click()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '对话模式：单模型聊天' }).click()
  await page.getByRole('option', { name: '多模型讨论' }).click()
  await page.getByRole('switch', { name: '联网搜索' }).click()
  await trigger.click()
  await expect(task).toHaveText('快速回答')
  await page.keyboard.press('Escape')
  await page.getByLabel('消息', { exact: true }).fill('请交叉核实')
  const { path, body } = await inspectSend(page)
  expect(path).toBe('/api/discussion/start')
  expect(body).toMatchObject({ task_intent: 'quick', model_ids: ['fixture-model-0', 'fixture-model-1'], web_search: true })
})

test('已有项目的历史会话可继续规划，资料调研遵守项目联网限制', async ({ page }) => {
  await openChat(page, true)
  await page.locator('.project-context-bar summary').click()
  const task = page.getByRole('combobox', { name: '任务目标' })
  await task.click()
  await page.getByRole('option', { name: '快速回答' }).click()
  await task.click()
  await page.getByRole('option', { name: '资料调研' }).click()
  await expect(page.getByRole('button', { name: '对话模式：多模型讨论' })).toBeVisible()
  const web = page.getByRole('switch', { name: '联网搜索' })
  await expect(web).toBeDisabled()
  await expect(web).toHaveAttribute('aria-checked', 'false')
  await task.click()
  await page.getByRole('option', { name: '项目规划' }).click()
  await page.keyboard.press('Escape')
  await page.getByLabel('消息', { exact: true }).fill('请继续规划')
  const { body } = await inspectSend(page)
  expect(body).toMatchObject({ task_intent: 'planning', web_search: false })
})

test('管理项目从会话资料直达当前项目档案，重复进入也不保留其他标签', async ({ page }) => {
  await openChat(page, true)
  const openProject = async () => {
    await page.getByRole('button', { name: '选择参考知识库', exact: true }).click()
    await page.getByRole('dialog', { name: '参考知识库' }).getByRole('button', { name: '管理项目' }).click()
    await expect(page.getByRole('combobox', { name: '选择项目' })).toHaveText('迁移方案')
    await expect(page.getByRole('tab', { name: '项目档案' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByRole('button', { name: '编辑档案' })).toBeVisible()
  }
  await openProject()
  await page.getByRole('tab', { name: '历史对话' }).click()
  await page.getByRole('button', { name: '返回会话' }).click()
  await openProject()
})
