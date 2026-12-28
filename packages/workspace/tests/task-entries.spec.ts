import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

const fixture = 'http://127.0.0.1:18003'
async function expandContext(page: Page) {
  const panel = page.locator('.project-context-bar.empty')
  await expect(panel).toHaveJSProperty('open', false)
  await panel.locator('summary').click()
  await expect(panel).toHaveJSProperty('open', true)
}

test('task context stays collapsed on selection and has equal expanded heights', async ({ page, request }) => {
  const session = await (await request.post(fixture + '/api/sessions/', { data: {
    title: '任务面板折叠验证', model_ids: ['fixture-model-0', 'fixture-model-1'],
  } })).json()
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    return url.pathname.startsWith('/api/') ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
  })
  const artifacts = logPath('task-context-compact')
  await fs.mkdir(artifacts, { recursive: true })
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${session.id}"] .session-open`).click()
    await page.getByRole('textbox', { name: '消息', exact: true }).fill('保留草稿和上下文设置')
    const panel = page.locator('.project-context-bar.empty')
    for (const { width, theme } of [
      { width: 1366, theme: 'light' }, { width: 1024, theme: 'dark' },
      { width: 390, theme: 'dark' }, { width: 390, theme: 'light' },
    ]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 })
      if (width === 390 && await page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true }).isVisible()) {
        await page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true }).click()
      }
      if (await page.locator('html').getAttribute('data-theme') !== theme) {
        await page.getByRole('button', { name: theme === 'dark' ? '切换深色模式' : '切换浅色模式', exact: true }).click()
      }
      const heights: number[] = []
      for (const mode of ['快速回答', '资料调研', '项目规划']) {
        const choice = page.getByRole('button', { name: new RegExp('^' + mode) })
        await choice.click()
        await expect(choice).toHaveAttribute('aria-pressed', 'true')
        await expandContext(page)
        await expect(choice).toBeEnabled()
        await expect(page.getByRole('combobox', { name: '所属项目', exact: true })).toHaveCount(1)
        await expect(panel.locator('.context-help, .context-note, .context-check small')).toHaveCount(0)
        heights.push(await panel.evaluate(element => element.getBoundingClientRect().height))
        await panel.scrollIntoViewIfNeeded()
        await page.screenshot({ path: path.join(artifacts, `${width}-${theme}-${mode}.png`), animations: 'disabled' })
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      }
      expect(Math.max(...heights) - Math.min(...heights)).toBeLessThan(1)
      await page.getByRole('button', { name: '新建项目', exact: true }).click()
      await expect(page.getByLabel('项目名称', { exact: true })).toBeVisible()
      expect(await panel.evaluate(element => element.getBoundingClientRect().height)).toBe(heights[0])
      await page.keyboard.press('Escape')
      await expect(page.getByRole('dialog', { name: '新建项目' })).toBeHidden()
      await page.getByRole('button', { name: /^快速回答/ }).click()
      await expect(panel).toHaveJSProperty('open', false)
      await page.getByRole('button', { name: /^项目规划/ }).click()
      await expandContext(page)
      await expect(page.locator('.task-project-form')).toBeHidden()
      await page.getByRole('button', { name: /^项目规划/ }).click()
      await expect(panel).toHaveJSProperty('open', false)
      await expect(page.getByRole('textbox', { name: '消息', exact: true })).toHaveValue('保留草稿和上下文设置')
    }
  } finally {
    await request.delete(fixture + `/api/sessions/${session.id}`)
  }
})

test('task entries preserve drafts and produce scoped, persistent runs', async ({ page, request }) => {
  const ids: string[] = []
  for (const title of ['快速入口验证', '研究入口验证', '规划入口验证']) {
    const result = await request.post(fixture + '/api/sessions/', { data: { title, model_ids: ['fixture-model-0', 'fixture-model-1'] } })
    expect(result.status()).toBe(201)
    ids.push((await result.json()).id)
  }
  let failContext = false, projectCreates = 0
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname.endsWith('/context') && route.request().method() === 'PUT' && failContext) {
      failContext = false
      return route.fulfill({ status: 503, json: { detail: '模拟关联失败，请重试' } })
    }
    if (url.pathname === '/api/projects' && route.request().method() === 'POST') projectCreates++
    await route.continue({ url: fixture + url.pathname + url.search })
  })
  const artifacts = logPath('task-entries')
  await fs.mkdir(artifacts, { recursive: true })
  const shot = async (name: string) => {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: path.join(artifacts, name + '.png'), fullPage: true, animations: 'disabled' })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  }
  const open = async (id: string) => {
    await page.locator(`[data-session-id="${id}"] .session-open`).click()
    await expect(page.getByLabel('消息', { exact: true })).toBeEnabled()
    await expect(page.locator('.task-launcher')).toBeVisible()
  }
  const send = async (url: string) => {
    const accepted = page.waitForResponse(response => response.url().includes(url) && response.request().method() === 'POST')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const response = await accepted
    expect(response.status()).toBe(202)
    const receipt = await response.json()
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible({ timeout: 40_000 })
    const result = await request.get(fixture + `/api/research/sessions/${receipt.session_id}`)
    expect(result.ok()).toBe(true)
    return { body: response.request().postDataJSON(), snapshot: await result.json() }
  }
  try {
    await page.goto('/')
    await open(ids[0]!)
    await shot('welcome-1366')
    await page.getByLabel('消息', { exact: true }).fill('保留这段草稿，再帮我理清条件。')
    await page.getByRole('button', { name: /^资料调研/ }).click()
    await expandContext(page)
    await expect(page.getByRole('button', { name: '配置搜索', exact: true })).toHaveCount(0)
    await expect(page.getByRole('combobox', { name: '所属项目', exact: true })).toHaveCount(1)
    await expect(page.getByRole('combobox', { name: '所属项目', exact: true })).toHaveText('独立会话')
    await expect(page.locator('.context-scope-note')).toHaveCount(0)
    await expect(page.getByRole('checkbox', { name: '查找相关项目对话', exact: true })).not.toBeChecked()
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'true')
    await expect(page.getByLabel('消息', { exact: true })).toHaveValue('保留这段草稿，再帮我理清条件。')
    await expect(page.locator('.task-explanation')).toHaveCount(0)
    await shot('research-default')
    await page.getByRole('button', { name: /^快速回答/ }).click()
    const quick = await send('/api/chat/send')
    expect(quick.body.task_intent).toBe('quick')
    expect(quick.body.model_id).toBe('fixture-model-0')
    expect(quick.body.web_search).toBe(false)
    expect(quick.snapshot.runs[0].options.task_intent).toBe('quick')
    await page.reload()
    await expect(page.locator('.composer-caption')).toContainText('快速回答')

    await open(ids[1]!)
    await page.getByRole('button', { name: /^资料调研/ }).click()
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'true')
    await page.getByLabel('消息', { exact: true }).fill('对比课程费用，并核查资料适用时间。')
    const research = await send('/api/discussion/start')
    expect(research.body.task_intent).toBe('research')
    expect(research.body.model_ids).toEqual(['fixture-model-0', 'fixture-model-1'])
    expect(new Set(research.snapshot.searches.map((item: { model_id: string }) => item.model_id)).size).toBe(2)
    expect(research.snapshot.sources.some((item: { kind: string }) => item.kind === 'web')).toBe(true)

    await open(ids[2]!)
    await page.getByLabel('消息', { exact: true }).fill('请结合当前项目约束，安排下一步。')
    await page.getByRole('button', { name: /^项目规划/ }).click()
    await expandContext(page)
    await expect(page.getByRole('combobox', { name: '所属项目', exact: true })).toHaveCount(1)
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
    await page.locator('.task-launcher').getByRole('button', { name: '新建项目', exact: true }).click()
    await page.getByLabel('项目名称', { exact: true }).fill('入口创建的学习计划')
    await page.getByLabel('项目目标', { exact: true }).fill('八周内完成基础课程')
    await page.getByLabel('限制条件', { exact: true }).fill('预算 7300 元，每周最多五小时')
    await shot('planning-form-1366')
    await page.setViewportSize({ width: 1024, height: 900 })
    await shot('planning-form-1024')
    await page.setViewportSize({ width: 390, height: 844 })
    await shot('planning-form-390')
    failContext = true
    await page.getByRole('button', { name: '创建并关联', exact: true }).click()
    await expect(page.locator('.task-launcher [role="alert"]')).toContainText('模拟关联失败')
    await expect(page.getByLabel('项目目标', { exact: true })).toHaveValue('八周内完成基础课程')
    await page.getByRole('button', { name: '关联已创建的项目', exact: true }).click()
    await expect(page.getByRole('dialog', { name: '新建项目' })).toBeHidden()
    await page.keyboard.press('Escape')
    expect(projectCreates).toBe(1)
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeEnabled()
    await shot('planning-ready-390')
    const planning = await send('/api/discussion/start')
    expect(planning.body.task_intent).toBe('planning')
    expect(planning.snapshot.runs[0].context_snapshot.project.profile.constraints).toContain('7300')
    expect(planning.snapshot.runs[0].context_snapshot.memory_enabled).toBe(true)
    await page.reload()
    await expect(page.locator('.composer-caption')).toContainText('项目规划')
    await expect(page.locator('.project-context-bar summary')).toContainText('入口创建的学习计划')
  } finally {
    for (const id of ids) await request.delete(fixture + `/api/sessions/${id}`)
  }
})

test('the shared project selector preserves restrictions and memory choices across task modes', async ({ page, request }) => {
  const project = await (await request.post(fixture + '/api/projects', { data: {
    name: '统一入口的本地研究', profile: { goal: '核对项目资料' }, allow_web_search: false, allowed_model_ids: ['fixture-model-1'],
  } })).json()
  const session = await (await request.post(fixture + '/api/sessions/', { data: {
    title: '统一项目入口验证', model_ids: ['fixture-model-0', 'fixture-model-1'],
  } })).json()
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    return url.pathname.startsWith('/api/') ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
  })
  const artifacts = logPath('task-entries')
  await fs.mkdir(artifacts, { recursive: true })
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${session.id}"] .session-open`).click()
    const draft = page.getByRole('textbox', { name: '消息', exact: true })
    await draft.fill('切换项目时保留这段草稿。')
    await page.getByRole('button', { name: /^资料调研/ }).click()
    await expandContext(page)
    const selector = page.getByRole('combobox', { name: '所属项目', exact: true })
    const recall = page.getByRole('checkbox', { name: '查找相关项目对话', exact: true })
    const memory = page.getByRole('checkbox', { name: '使用记忆和决策', exact: true })
    await expect(selector).toHaveCount(1)
    await expect(page.getByRole('combobox')).toHaveCount(1)
    await expect(recall).toBeDisabled()
    await expect(recall).not.toBeChecked()
    await selector.click()
    await page.getByRole('option', { name: /^统一入口的本地研究/ }).click()
    await expect(selector).toHaveText(project.name)
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'false')
    await expect(page.getByRole('button', { name: '选择模型', exact: true })).toContainText('1 个模型')
    await expect(recall).toBeEnabled()
    await expect(recall).toBeChecked()
    await memory.uncheck()
    await expect(recall).toBeDisabled()
    await expect(recall).not.toBeChecked()
    await expect.poll(async () => (await (await request.get(fixture + `/api/sessions/${session.id}/context`)).json()).use_memory).toBe(false)
    await page.getByRole('button', { name: '切换深色模式', exact: true }).click()
    for (const width of [1366, 1024, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 })
      if (width === 390) await page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true }).click()
      if (!(await selector.isVisible())) await expandContext(page)
      await selector.scrollIntoViewIfNeeded()
      await page.screenshot({ path: path.join(artifacts, `unified-research-dark-${width}.png`), animations: 'disabled' })
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    }
    await selector.focus()
    await page.keyboard.press('Home')
    await page.keyboard.press('Enter')
    await expect(selector).toHaveText('独立会话')
    await expect(page.locator('.context-scope-note')).toHaveCount(0)
    await page.getByRole('button', { name: /^项目规划/ }).click()
    await expandContext(page)
    // Choosing a task must not opt a session back into memory or history.
    await expect(memory).not.toBeChecked()
    await expect(recall).not.toBeChecked()
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
    await expect(draft).toHaveValue('切换项目时保留这段草稿。')
    await page.getByRole('button', { name: /^快速回答/ }).click()
    await expandContext(page)
    await selector.click()
    await page.getByRole('option', { name: /^统一入口的本地研究/ }).click()
    await expect(page.getByRole('button', { name: '选择模型', exact: true })).toContainText('研究模型乙')
    await expect(memory).not.toBeChecked()
    await expect(draft).toHaveValue('切换项目时保留这段草稿。')
    await page.reload()
    await expect(page.locator('.project-context-bar summary')).toContainText(project.name)
  } finally {
    await request.delete(fixture + `/api/sessions/${session.id}`)
  }
})

test('automatic research uses no configuration preflight and respects each project', async ({ page, request }) => {
  const project = await (await request.post(fixture + '/api/projects', { data: {
    name: '禁止联网的项目', profile: { goal: '使用本地资料' }, allow_web_search: false, allowed_model_ids: ['fixture-model-1'],
  } })).json()
  const first = await (await request.post(fixture + '/api/sessions/', { data: { title: '设置迟到 A', model_ids: ['fixture-model-0', 'fixture-model-1'] } })).json()
  const second = await (await request.post(fixture + '/api/sessions/', { data: { title: '限制项目 B', model_ids: ['fixture-model-1'], project_id: project.id } })).json()
  let preflights = 0
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname === '/api/research/settings') preflights++
    await route.continue({ url: fixture + url.pathname + url.search })
  })
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${first.id}"] .session-open`).click()
    await expect(page.getByLabel('消息', { exact: true })).toBeEnabled()
    await page.getByLabel('消息', { exact: true }).fill('A 的问题草稿')
    await page.getByRole('button', { name: /^资料调研/ }).click()
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toBeChecked()
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeEnabled()
    await page.locator(`[data-session-id="${second.id}"] .session-open`).click()
    await expect(page.getByLabel('消息', { exact: true })).toBeEnabled()
    await page.getByLabel('消息', { exact: true }).fill('B 的独立草稿')
    expect(preflights).toBe(0)
    await expect(page.getByRole('button', { name: /^资料调研/ })).toBeEnabled()
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'false')
    await expect(page.getByRole('button', { name: /^资料调研/ })).toHaveAttribute('aria-pressed', 'false')
    await expect(page.getByLabel('消息', { exact: true })).toHaveValue('B 的独立草稿')
    await page.getByRole('button', { name: /^资料调研/ }).focus()
    await page.keyboard.press('Enter')
    await expandContext(page)
    await expect(page.locator('.task-launcher')).toContainText('项目禁止联网')
    await expect(page.getByRole('switch', { name: '联网搜索', exact: true })).toHaveAttribute('aria-checked', 'false')
    await expect(page.getByRole('button', { name: '选择模型', exact: true })).toContainText('1 个模型')
    await page.locator(`[data-session-id="${first.id}"] .session-open`).click()
    await expect(page.getByLabel('消息', { exact: true })).toHaveValue('A 的问题草稿')
    await expect(page.getByRole('button', { name: /^资料调研/ })).toHaveAttribute('aria-pressed', 'true')
  } finally {
    await request.delete(fixture + `/api/sessions/${first.id}`)
    await request.delete(fixture + `/api/sessions/${second.id}`)
  }
})
