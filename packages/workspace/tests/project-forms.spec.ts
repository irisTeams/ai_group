import { expect, test, type Page } from '@playwright/test'

const updated_at = '2026-12-26T10:00:00Z'
const example = {
  id: 'sample', name: '学习计划', version: 1, updated_at, profile: { goal: '学习目标' },
  allowed_model_ids: [], knowledge_base_ids: [], include_personal: true, allow_web_search: false, archived: false,
}

function memories(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    id: 'memory-' + index, topic: '偏好 ' + index, content: '回答时先列出主要结论。', kind: 'preference',
    status: 'confirmed', scope_key: 'personal', version: 2, sources: [], origin: 'manual', expired: false,
  }))
}

async function mockProjects(page: Page, records = memories(1)) {
  await page.addInitScript(() => localStorage.setItem('ai_group_sidebar_tab', 'projects'))
  const data: Record<string, unknown> = {
    '/api/projects': { items: [example] },
    '/api/memory/items': { items: records, core_char_used: 64, core_char_limit: 12000 },
    '/api/memory/settings': { enabled: true, suggest_after_run: true, recall_history: true },
    '/api/knowledge/bases': { items: [{ id: 'kb', name: '课程资料', enabled: true, doc_count: 2 }] },
    '/api/models/configs': { items: [{ id: 'm', name: '学习助手', enabled: true }] },
    '/api/attachments/capabilities': { groups: [] },
  }
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/memory/items' && url.searchParams.get('scope_key') !== 'personal') {
      return route.fulfill({ json: { items: [], core_char_used: 0, core_char_limit: 12000 } })
    }
    return route.fulfill({ json: data[url.pathname] || { items: [] } })
  })
}

test('项目表单切换不移动，保存失败保留输入，已保存后刷新失败不会再次创建', async ({ page }) => {
  await mockProjects(page)
  let writes = 0
  let retryList = false
  const payloads: unknown[] = []
  await page.route('**/api/projects', route => {
    const request = route.request()
    if (request.method() === 'POST') {
      payloads.push(request.postDataJSON())
      if (++writes === 1) return route.fulfill({ status: 503, json: { detail: '暂时无法保存' } })
      return route.fulfill({ status: 201, json: { ...example, ...request.postDataJSON(), id: 'created' } })
    }
    if (writes === 2 && !retryList) return route.fulfill({ status: 503, json: { detail: '列表不可用' } })
    return route.fulfill({ json: { items: retryList ? [example, { ...example, name: '新计划', id: 'created' }] : [example] } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '新建项目' }).click()
  const editor = page.getByRole('dialog', { name: '新建项目' })
  const name = editor.getByLabel('项目名称')
  await name.fill('新计划')
  const save = editor.getByRole('button', { name: '保存项目' })
  const before = await save.boundingBox()
  await editor.getByRole('tab', { name: '模型与资料范围' }).click()
  await editor.getByLabel('课程资料').check()
  await editor.getByLabel('学习助手').check()
  expect(await save.boundingBox()).toEqual(before)
  await save.click()
  await expect(editor.getByRole('alert')).toContainText('暂时无法保存')
  await expect(name).toHaveValue('新计划')
  await expect(editor.getByLabel('课程资料')).toBeChecked()
  await save.click()
  await expect(editor).toBeHidden()
  await expect(page.getByRole('combobox', { name: '选择项目' })).toHaveText('新计划')
  await expect(page.getByRole('alert')).toContainText('项目已保存')
  retryList = true
  await page.getByRole('button', { name: '重试' }).click()
  await expect(page.getByRole('alert')).toBeHidden()
  expect(payloads[0]).toMatchObject({ allowed_model_ids: ['m'], knowledge_base_ids: ['kb'] })
  expect(payloads[1]).toEqual(payloads[0])
  expect(writes).toBe(2)
})

test('记忆编辑保留列表位置、保存失败可直接重试，嵌套菜单按两次 Esc 返回原按钮', async ({ page }) => {
  const records = memories(20)
  await mockProjects(page, records)
  let attempts = 0
  await page.route('**/api/memory/items/memory-16', route => {
    if (++attempts === 1) return route.fulfill({ status: 503, json: { detail: '未能保存记忆' } })
    const body = route.request().postDataJSON()
    const saved = { ...records[16]!, content: body.content, version: 3 }
    records[16] = saved
    return route.fulfill({ json: saved })
  })
  await page.goto('/')
  const row = page.locator('.memory-item').filter({ hasText: '偏好 16' })
  const edit = row.getByRole('button', { name: '编辑', exact: true })
  await edit.scrollIntoViewIfNeeded()
  const scroll = () => page.locator('.projects-page').evaluate(el => el.scrollTop)
  const before = await scroll()
  await edit.click()
  const modal = page.getByRole('dialog', { name: '编辑记忆' })
  await modal.getByRole('combobox', { name: '记忆类型' }).click()
  await page.keyboard.press('Escape')
  await expect(modal).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(edit).toBeFocused()
  expect(await scroll()).toBe(before)
  await edit.click()
  const content = modal.getByLabel('记忆内容')
  const submit = modal.getByRole('button', { name: '保存记忆' })
  await content.fill('先给出简要结论。')
  await submit.click()
  await expect(modal.getByRole('alert')).toContainText('未能保存记忆')
  await expect(content).toHaveValue('先给出简要结论。')
  await submit.click()
  await expect(row).toContainText('先给出简要结论。')
  await expect(edit).toBeFocused()
  expect(await scroll()).toBe(before)
  expect(attempts).toBe(2)
})

test('版本切换不改变弹窗位置，恢复旧记忆后进入待确认列表', async ({ page }) => {
  const records = memories(1)
  await mockProjects(page, records)
  await page.setViewportSize({ width: 320, height: 580 })
  await page.route('**/records/memory/memory-0/versions', route => route.fulfill({ json: { items: [
    { version: 2, snapshot: records[0], reason: '手动修订', created_at: updated_at },
    { version: 1, snapshot: { ...records[0], content: '旧偏好'.repeat(100) }, reason: '原始版本', created_at: updated_at },
  ] } }))
  let body: unknown
  await page.route('**/records/memory/memory-0/restore', route => {
    body = route.request().postDataJSON()
    records[0] = { ...records[0]!, content: '旧偏好', status: 'candidate', version: 3 }
    return route.fulfill({ json: records[0] })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '版本', exact: true }).click()
  const modal = page.getByRole('dialog', { name: '版本记录' })
  const restore = modal.getByRole('button', { name: '恢复此版本' })
  await expect(restore).toBeDisabled()
  const first = modal.getByRole('button', { name: /第 1 版/ })
  await first.waitFor()
  const before = await modal.boundingBox()
  await first.click()
  await expect(restore).toBeEnabled()
  expect(await modal.boundingBox()).toEqual(before)
  await restore.click()
  await expect(page.getByRole('tab', { name: '待确认', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.memory-item')).toContainText('旧偏好')
  expect(body).toEqual({ expected_version: 2, restore_version: 1 })
})
