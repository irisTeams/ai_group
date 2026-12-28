import { expect, test, type Page } from '@playwright/test'
import { longConversation } from './fixtures/longConversation'

function gate() {
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  return { wait, release }
}

async function workspace(page: Page) {
  const sessions = ['甲', '乙', '丙', '新'].map((label, i) => {
    const { session, snapshot } = longConversation(i === 3 ? 0 : 3, 'chat-' + i)
    session.title = '会话' + label
    session.updated_at = new Date(Date.UTC(2026, 1, 4 - i)).toISOString()
    session.is_discussing = false
    session.phase = i === 3 ? 'idle' : 'done'
    for (const run of snapshot.runs) run.status = 'done'
    for (const item of session.messages!) if (item.type === 'user') item.content = session.title + '的问题'
    session.timeline = { remaining: 0, research: snapshot }
    return session
  })
  const requests: string[] = []
  const held = new Map<string, Promise<void>>()
  let created = false
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (!path.startsWith('/api/')) return route.continue()
    const key = route.request().method() + ' ' + path
    requests.push(key)
    await held.get(key)
    if (key === 'POST /api/sessions/') {
      created = true
      return route.fulfill({ json: sessions[3] })
    }
    if (path === '/api/sessions/') return route.fulfill({ json: { items: sessions.slice(0, created ? 4 : 3)
      .map(item => ({ ...item, messages: undefined, timeline: undefined })) } })
    const session = sessions.find(item => path === '/api/sessions/' + item.id)
    if (session) return route.fulfill({ json: session })
    if (path === '/api/models/configs') return route.fulfill({ json: { items: sessions[0]!.model_ids.map((id, index) => ({
      id, name: '讨论模型' + index, model_name: id, enabled: true, has_api_key: true, is_chief_judge: !index, provider_id: 'fixture',
    })) } })
    if (path === '/api/attachments/capabilities') return route.fulfill({ json: { max_files: 6, groups: [] } })
    if (path === '/api/memory/settings') return route.fulfill({ json: { enabled: false, recall_history: false } })
    if (path === '/api/research/settings') return route.fulfill({ json: { enabled: true, ready: true } })
    if (path === '/api/discussion/start') return route.fulfill({ status: 503, json: { detail: '模拟发送失败' } })
    return route.fulfill({ json: { items: [] } })
  })
  return { requests, held }
}

const row = (page: Page, index: number) => page.locator('[data-session-id="chat-' + index + '"] .session-open')

test('session navigation paints complete conversations and ignores duplicate and late selections', async ({ page }) => {
  const { requests, held } = await workspace(page)
  const slow = gate()
  held.set('GET /api/sessions/chat-1', slow.wait)
  await page.goto('/')
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await input.fill('未发送的甲草稿')
  const original = await page.locator('.messages-scroll').elementHandle()
  const frames = await page.evaluateHandle(() => {
    const invalid: string[] = []
    let frame = 0
    const inspect = () => {
      const title = document.querySelector('.breadcrumb-current')?.textContent || ''
      const transcript = document.querySelector('.messages-scroll')?.textContent || ''
      if (!transcript.includes(title + '的问题') || document.querySelector('.workspace-loading')) invalid.push(title)
      frame = requestAnimationFrame(inspect)
    }
    inspect()
    return () => { cancelAnimationFrame(frame); return invalid }
  })
  await row(page, 0).click()
  await row(page, 1).click()
  await row(page, 1).click()
  await expect(page.locator('.session-loading')).toBeVisible()
  await expect(page.locator('.chat-area')).toHaveAttribute('inert', '')
  await expect(row(page, 0)).toHaveAttribute('aria-current', 'page')
  await expect(page.locator('.new-session-button')).toContainText('新建会话')
  expect(await original!.evaluate(node => node.isConnected)).toBe(true)
  await row(page, 2).click()
  await expect(row(page, 2)).toHaveAttribute('aria-current', 'page')
  await expect(input).toHaveValue('')
  const stale = page.waitForResponse(response => new URL(response.url()).pathname === '/api/sessions/chat-1')
  slow.release()
  await (await stale).finished()
  await expect(page.locator('.messages-scroll')).toContainText('会话丙的问题')
  expect(requests.filter(key => key === 'GET /api/sessions/chat-0')).toHaveLength(1)
  expect(requests.filter(key => key === 'GET /api/sessions/chat-1')).toHaveLength(1)
  await row(page, 0).click()
  await expect(input).toHaveValue('未发送的甲草稿')
  expect(await frames.evaluate(stop => stop())).toEqual([])
})

test('settings round trip preserves the reader, draft and keyboard focus without an entrance animation', async ({ page }) => {
  await workspace(page)
  await page.setViewportSize({ width: 1366, height: 820 })
  await page.goto('/')
  await page.getByLabel('消息', { exact: true }).fill('保留草稿')
  await page.evaluate(() => document.fonts.ready)
  const viewport = page.locator('.messages-scroll')
  await expect.poll(() => viewport.evaluate(el => el.scrollTop)).toBeGreaterThan(400)
  const reader = await viewport.elementHandle()
  await viewport.evaluate(el => new Promise<void>(resolve => {
    el.addEventListener('scroll', () => resolve(), { once: true })
    el.scrollTop = 160
  }))
  await page.locator('.sidebar-settings').click()
  await expect(page.locator('.chat-area')).toHaveCount(0)
  await expect(page.locator('.settings-return')).toBeFocused()
  await expect(page.locator('.settings-workspace')).toHaveCSS('animation-name', 'none')
  await page.locator('.settings-return').press('Enter')
  await expect(page.locator('.header-session-title')).toBeFocused()
  await expect(page.locator('.chat-area')).toHaveCSS('animation-name', 'none')
  await expect(page.getByLabel('消息', { exact: true })).toHaveValue('保留草稿')
  expect(await reader!.evaluate(el => el === document.querySelector('.messages-scroll'))).toBe(true)
  expect(await viewport.evaluate(el => el.scrollTop)).toBe(160)
})

test('a slow category change keeps the current panel visible and cannot override a newer choice', async ({ page }) => {
  await workspace(page)
  const chunk = gate()
  await page.route(url => /\/ModelConfigPage(?:\.vue|-[^/]+\.js)$/.test(url.pathname), async route => {
    await chunk.wait
    await route.fallback()
  })
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/')
  await page.locator('.sidebar-settings').click()
  const first = page.getByRole('button', { name: '外观', exact: true })
  const models = page.getByRole('button', { name: '模型配置', exact: true })
  await models.click()
  await expect(models).toHaveAttribute('aria-busy', 'true')
  await expect(page.locator('.settings-content .page-title')).toHaveText('外观')
  await first.click()
  const finished = page.waitForResponse(response => response.url().includes('ModelConfigPage'))
  chunk.release()
  await (await finished).finished()
  await expect(first).toHaveAttribute('aria-current', 'page')
  await models.click()
  await expect(models).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('button', { name: '添加模型', exact: true })).toBeVisible()
})

test('startup shortcuts and a late new conversation cannot interrupt settings', async ({ page }) => {
  const { requests, held } = await workspace(page)
  const initial = gate(), creation = gate()
  held.set('GET /api/sessions/chat-0', initial.wait)
  held.set('POST /api/sessions/', creation.wait)
  await page.goto('/')
  await expect.poll(() => requests.includes('GET /api/sessions/chat-0')).toBe(true)
  expect(await page.evaluate(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', cancelable: true })))).toBe(true)
  expect(requests).not.toContain('POST /api/sessions/')
  initial.release()
  await page.locator('.new-session-button').click()
  await expect.poll(() => requests.includes('POST /api/sessions/')).toBe(true)
  await expect(page.locator('.messages-scroll')).toContainText('会话甲的问题')
  await page.locator('.sidebar-settings').click()
  const opened = page.waitForResponse(response => new URL(response.url()).pathname === '/api/sessions/chat-3')
  creation.release()
  await (await opened).finished()
  await expect(row(page, 3)).toHaveAttribute('aria-busy', 'false')
  await expect(page.locator('.settings-return')).toBeFocused()
  await page.locator('.settings-return').click()
  await expect(page.locator('.breadcrumb-current')).toHaveText('会话新')
  await expect(page.locator('.welcome')).toBeVisible()
})

test('menus stay within narrow workspaces and sending swaps its icon in a single frame', async ({ page }) => {
  const { held } = await workspace(page)
  const sending = gate()
  held.set('POST /api/discussion/start', sending.wait)
  await page.setViewportSize({ width: 768, height: 750 })
  await page.goto('/')
  const trigger = page.getByRole('button', { name: '选择模型', exact: true })
  for (const width of [768, 930, 1050, 390]) {
    await page.setViewportSize({ width, height: 750 })
    if (width < 768) await page.locator('.sidebar .collapse-button').click()
    await trigger.click()
    const menu = page.locator('.picker-menu')
    await expect(menu).toHaveCSS('animation-name', 'none')
    await expect(page.getByLabel('搜索可用模型')).toBeFocused()
    const box = (await menu.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    expect(box.y + box.height).toBeLessThanOrEqual(750)
    await page.keyboard.press('Escape')
    await expect(trigger).toBeFocused()
  }
  await page.locator('.mode-trigger').click()
  await expect(page.locator('.mode-menu')).toHaveCSS('animation-name', 'none')
  await page.keyboard.press('Escape')
  await expect(page.locator('.mode-trigger')).toBeFocused()
  const input = page.getByLabel('消息', { exact: true })
  await input.fill('发送测试')
  const button = page.locator('.send-button')
  expect(await button.evaluate(el => new Promise<boolean>(resolve => {
    if (!(el instanceof HTMLButtonElement)) return resolve(false)
    el.click()
    requestAnimationFrame(() => resolve(el.children.length === 1 && !!el.querySelector('.loading-ring')))
  }))).toBe(true)
  sending.release()
  await expect(input).toHaveValue('发送测试')
  await expect(button.locator('svg')).toHaveCount(1)
})
