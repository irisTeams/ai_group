import { expect, test, type Page } from '@playwright/test'
import { selectSettings } from './helpers/settings'

async function prepare(page: Page, section: 'memory' | 'budget' | 'search') {
  await page.addInitScript(key => {
    localStorage.setItem('ai_group_sidebar_tab', 'settings')
    localStorage.setItem('ai_group_settings_section', key)
  }, section)
  await page.route(url => url.pathname.startsWith('/api/'), route => route.fulfill({ json: { items: [] } }))
  await page.route('**/api/attachments/capabilities', route => route.fulfill({ json: { groups: [] } }))
}

async function refocus(page: Page) {
  await page.evaluate(() => {
    for (let i = 0; i < 6; i++) window.dispatchEvent(new Event('focus'))
  })
}

test('记忆偏好合并其他窗口的修改，保存草稿不会重新打开已关闭的记忆', async ({ page }) => {
  await prepare(page, 'memory')
  const settings = { enabled: true, suggest_after_run: true, recall_history: true }
  const writes: unknown[] = []
  let reads = 0
  await page.route('**/api/memory/settings', route => {
    if (route.request().method() === 'PUT') {
      const patch = route.request().postDataJSON()
      writes.push(patch)
      Object.assign(settings, patch)
    } else reads++
    return route.fulfill({ json: settings })
  })
  await page.goto('/')
  const enabled = page.getByRole('switch', { name: '使用长期记忆' })
  const recall = page.getByRole('switch', { name: '查找相关项目对话' })
  await recall.click()
  const before = reads
  settings.enabled = false
  await refocus(page)
  await expect(enabled).toHaveAttribute('aria-checked', 'false')
  await expect(recall).toHaveAttribute('aria-checked', 'false')
  await expect(recall).toBeDisabled()
  expect(reads - before).toBe(1)
  await page.getByRole('button', { name: '保存记忆设置' }).click()
  await expect(page.getByText('记忆设置已保存')).toBeVisible()
  expect(writes).toEqual([{ recall_history: false }])
  expect(settings.enabled).toBe(false)
  await page.getByRole('button', { name: '返回会话' }).click()
  const summary = page.locator('.project-context-bar summary')
  await expect(summary).toContainText('全局记忆已关闭')
  settings.enabled = true
  await refocus(page)
  await expect(summary).toContainText('个人记忆已开启')
})

test('回到预算页保留草稿，其他窗口修改同一项时先提示再保存', async ({ page }) => {
  await prepare(page, 'budget')
  const settings = {
    enforce_limits: true, max_model_calls: 40, max_search_calls: 12,
    max_total_tokens: 300000, max_output_tokens: 16384, max_response_models: 6,
  }
  const writes: unknown[] = []
  await page.route('**/api/research/budget', route => {
    if (route.request().method() === 'PUT') {
      const patch = route.request().postDataJSON()
      writes.push(patch)
      Object.assign(settings, patch)
    }
    return route.fulfill({ json: settings })
  })
  await page.goto('/')
  const model = page.getByLabel('每轮模型调用上限')
  const search = page.getByLabel('每轮搜索调用上限')
  const save = page.getByRole('button', { name: '保存预算' })
  await model.fill('50')
  await selectSettings(page, '外观')
  settings.max_search_calls = 7
  await selectSettings(page, '讨论预算')
  await expect(search).toHaveValue('7')
  await expect(model).toHaveValue('50')
  settings.max_model_calls = 39
  await save.click()
  await expect(page.getByRole('alert')).toContainText('其他窗口也修改了同一项')
  expect(writes).toEqual([])
  await expect(model).toHaveValue('50')
  await save.click()
  await expect(page.getByText('预算已保存，从下一轮开始生效。')).toBeVisible()
  expect(writes).toEqual([{ max_model_calls: 50 }])
  expect(settings.max_search_calls).toBe(7)
})

test('搜索密钥变更冲突保留草稿，不重放付费测试或移除操作', async ({ page }) => {
  await prepare(page, 'search')
  const settings = { ready: true, deepseek_enabled: true, has_api_key: true }
  let revision = 1
  const etag = () => '"v' + revision + '"'
  const writes: string[] = []
  await page.route(url => ['/api/research/settings', '/api/research/test'].includes(url.pathname), route => {
    const request = route.request()
    const method = request.method()
    if (method !== 'GET') {
      const tag = request.headers()['if-match']
      writes.push(method + ' ' + tag)
      if (tag !== etag()) return route.fulfill({ status: 412, json: { detail: '设置已变化' } })
      if (method === 'POST') return route.fulfill({ json: { status: 'ok', result_count: 1, elapsed_ms: 200, results: [] } })
      settings.deepseek_enabled = request.postDataJSON().deepseek_enabled
      revision++
    }
    return route.fulfill({ headers: { ETag: etag() }, json: settings })
  })
  await page.goto('/')
  const key = page.getByLabel('DeepSeek API 密钥')
  const save = page.getByRole('button', { name: '保存设置' })
  const check = page.getByRole('button', { name: '测试搜索' })
  const remove = page.getByRole('button', { name: '移除已保存的密钥' })
  const alert = page.getByRole('alert')
  await key.fill('simulated-key-draft')
  settings.deepseek_enabled = false
  revision++
  await save.click()
  await expect(alert).toContainText('其他窗口已修改搜索设置')
  await expect(key).toHaveValue('simulated-key-draft')
  await expect(page.getByRole('switch', { name: 'DeepSeek 备用搜索' })).toHaveAttribute('aria-checked', 'false')
  expect(writes).toEqual(['PUT "v1"'])
  await save.click()
  await expect(page.getByText('设置已保存')).toBeVisible()
  await expect(key).toHaveValue('')
  expect(settings.deepseek_enabled).toBe(false)
  revision++
  await check.click()
  await expect(alert).toContainText('其他窗口已修改搜索设置')
  expect(writes).toEqual(['PUT "v1"', 'PUT "v2"', 'POST "v3"'])
  await check.click()
  await expect(page.getByText('连接成功')).toBeVisible()
  revision++
  await refocus(page)
  await expect(page.getByText('连接成功')).toBeHidden()
  await remove.click()
  revision++
  await save.click()
  await expect(alert).toContainText('其他窗口已修改搜索设置')
  await expect(remove).toBeVisible()
  await expect(save).toBeDisabled()
  expect(writes).toEqual(['PUT "v1"', 'PUT "v2"', 'POST "v3"', 'POST "v4"', 'PUT "v5"'])
})
