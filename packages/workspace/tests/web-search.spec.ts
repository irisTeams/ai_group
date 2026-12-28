import { expect, test } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'
import { openSettings } from './helpers/settings'
import type { SearchSettings, SearchSettingsInput } from '../src/types'
import { logPath } from '../playwright.paths'

const port = Number(process.env.E2E_SEARCH_PORT || 18003)

test('only DeepSeek can be configured, tested, paused or cleared', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  await installLongConversation(page, 1, port)
  let settings: SearchSettings = { ready: true, deepseek_enabled: false, has_api_key: false }
  const saves: SearchSettingsInput[] = []
  const tests: unknown[] = []
  let done!: () => void
  const held = new Promise<void>(resolve => { done = resolve })
  await page.route('**/api/research/settings', route => {
    if (route.request().method() === 'PUT') {
      const data: SearchSettingsInput = route.request().postDataJSON()
      saves.push(data)
      settings = { ready: true, deepseek_enabled: data.deepseek_enabled,
        has_api_key: !data.clear_api_key && (!!data.api_key || settings.has_api_key) }
    }
    return route.fulfill({ json: settings })
  })
  await page.route('**/api/research/test', async route => {
    tests.push(route.request().postDataJSON())
    await held
    return route.fulfill({ json: { status: 'ok', provider: 'deepseek', result_count: 1, elapsed_ms: 200, results: [] } })
  })
  await page.goto('/')
  await openSettings(page, '联网搜索')
  const panel = page.locator('.research-settings')
  const save = panel.getByRole('button', { name: '保存设置', exact: true })
  const probe = panel.getByRole('button', { name: '测试搜索', exact: true })
  const key = panel.getByLabel('DeepSeek API 密钥')
  const toggle = panel.getByRole('switch')
  await expect(toggle).toHaveCount(1)
  await expect(toggle).not.toBeChecked()
  await expect(panel).not.toContainText(/免密|轮询|自有渠道|自定义|智谱|Kimi|Exa|Keenable|Parallel|Firecrawl/)
  await expect(panel.locator('input')).toHaveCount(1)
  await expect(key).toHaveAttribute('type', 'password')
  await expect(save).toBeDisabled()
  await toggle.click()
  await expect(toggle).toBeChecked()
  await expect(save).toBeDisabled()
  await expect(probe).toBeDisabled()
  await key.fill('  simulated-test-credential  ')
  await expect(save).toBeEnabled()
  const before = await panel.boundingBox()
  await probe.click()
  await expect(panel.locator('form')).toHaveAttribute('aria-busy', 'true')
  await expect(key).toBeDisabled()
  expect(await panel.boundingBox()).toEqual(before)
  expect(tests).toEqual([{ settings: { api_key: 'simulated-test-credential', deepseek_enabled: true }, query: 'DeepSeek' }])
  expect(saves).toHaveLength(0)
  done()
  await expect(panel.getByRole('status')).toHaveText('连接成功')
  expect(await panel.boundingBox()).toEqual(before)
  await save.click()
  await expect(key).toHaveValue('')
  await expect(key).toHaveAttribute('placeholder', /已保存/)
  await toggle.click()
  await save.click()
  await expect(save).toBeDisabled()
  expect(saves.at(-1)).toEqual({ deepseek_enabled: false })
  await probe.click()
  await expect(panel.getByRole('status')).toHaveText('连接成功')
  expect(tests.at(-1)).toEqual({ settings: { deepseek_enabled: false }, query: 'DeepSeek' })
  const remove = panel.getByRole('button', { name: '移除已保存的密钥' })
  await remove.click()
  await expect(key).toBeDisabled()
  await panel.getByRole('button', { name: '撤销移除' }).click()
  await expect(save).toBeDisabled()
  await remove.click()
  await save.click()
  await expect(remove).toHaveCount(0)
  expect(saves.at(-1)).toEqual({ deepseek_enabled: false, clear_api_key: true })
  for (const width of [1366, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 880 })
    await expect(panel).toBeVisible()
    expect(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    await page.screenshot({ path: logPath('search-' + width + '.png'), animations: 'disabled' })
  }
  expect(errors).toEqual([])
})

test('fallback keeps one query with the actual provider, previous error and source', async ({ page }) => {
  const { session, snapshot } = await installLongConversation(page, 1, port)
  session.phase = 'done'
  session.is_discussing = false
  const run = snapshot.runs[0]!
  run.status = 'done'
  run.options.web_search = true
  const common = { run_id: run.id, model_id: 'fixture-model-0', phase: 'proposal', query: '公开课程费用', created_at: new Date().toISOString() }
  snapshot.searches.push(
    { ...common, id: 'failed', provider: 'exa', status: 'failed', result_count: 0, error: '搜索服务限流', elapsed_ms: 300 },
    { ...common, id: 'success', provider: 'deepseek', status: 'complete', result_count: 1, elapsed_ms: 500 },
  )
  snapshot.sources.push({ id: 'W0123456789ab', run_id: run.id, search_id: 'success', kind: 'web',
    model_id: common.model_id, title: '课程公开资料', url: 'https://example.org/fees', excerpt: '课程每期费用',
    retrieved_at: common.created_at, locator: { provider: 'deepseek', fallback: true } })
  await page.goto('/')
  const details = page.locator('.research-details')
  await expect(details.locator('summary')).toContainText('1 次检索 · 1 条资料')
  await expect(details.locator('summary')).toContainText('DeepSeek 备用搜索')
  await details.locator('summary').click()
  await expect(details.locator('.search-query')).toHaveCount(1)
  await expect(details).toContainText('Exa · 搜索服务限流')
  await expect(details).toContainText('DeepSeek 备用搜索 · 已完成')
  await details.getByRole('button', { name: /检索资料/ }).click()
  await expect(details.getByRole('link', { name: /课程公开资料/ })).toHaveAttribute('href', 'https://example.org/fees')
})
