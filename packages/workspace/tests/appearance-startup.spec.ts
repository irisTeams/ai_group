import { expect, test, type Page } from '@playwright/test'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { installLongConversation } from './fixtures/longConversation'
import { openSettings, selectSettings } from './helpers/settings'

const output = logPath('workspace-appearance')
const fixture = 'http://127.0.0.1:18003'
const capture = (page: Page, name: string) => page.screenshot({ path: path.join(output, name + '.png'), animations: 'disabled' })

test('dark launch waits behind one quiet screen, offers recovery on delay and hands off once', async ({ page }) => {
  await page.clock.install()
  await page.addInitScript(() => {
    localStorage.setItem('ai-group-theme', 'dark')
    localStorage.setItem('ai-group-text-size', 'large')
  })
  let release!: () => void
  const paused = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname === '/api/sessions/') {
      await paused
      return route.fulfill({ json: { items: [], total: 0 } })
    }
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  await page.goto('/')
  const startup = page.locator('#startup')
  await expect(startup).toHaveCSS('background-color', 'rgb(25, 26, 29)')
  await expect(page.locator('#app')).toHaveAttribute('inert')
  await expect(startup.getByRole('status')).toHaveAccessibleName('正在打开 AI Group')
  await expect(startup.locator('img')).toHaveJSProperty('complete', true)
  expect(await startup.innerText()).toBe('')
  const mark = await startup.locator('img').boundingBox()
  await capture(page, 'startup-dark')
  await page.clock.fastForward(12500)
  await expect(startup.getByRole('button', { name: '重新加载' })).toBeVisible()
  expect(await startup.locator('img').boundingBox()).toEqual(mark)
  release()
  await expect(startup).toHaveCount(0)
  await expect(page.locator('#app')).not.toHaveAttribute('inert')
  await expect(page.getByRole('textbox', { name: '消息', exact: true })).toHaveCSS('font-size', '18px')
  await openSettings(page, '外观')
  await page.getByRole('button', { name: '返回会话', exact: true }).click()
  await expect(startup).toHaveCount(0)
})

test('reading size changes by keyboard, persists and preserves the draft on a round trip to settings', async ({ page }) => {
  await installLongConversation(page, 1)
  await page.goto('/')
  const answer = page.locator('.final-answer .markdown-body')
  const input = page.getByRole('textbox', { name: '消息', exact: true })
  await expect(answer).toHaveCSS('font-size', '16px')
  await expect(page.locator('.session-title').first()).toHaveCSS('font-size', '14px')
  await input.fill('这段草稿还没有发送。')
  await openSettings(page, '外观')
  const options = page.getByRole('radiogroup', { name: '界面字号' })
  const choice = (name: string) => options.getByRole('radio', { name, exact: true })
  await expect(choice('标准')).toBeChecked()
  await choice('标准').press('ArrowLeft')
  await expect(choice('紧凑')).toBeChecked()
  await expect(page.locator('.size-preview p')).toHaveCSS('font-size', '15px')
  await choice('大号').check()
  await expect(page.locator('.size-preview p')).toHaveCSS('font-size', '18px')
  await capture(page, 'appearance-large')
  await page.getByRole('button', { name: '返回会话', exact: true }).click()
  await expect(input).toHaveValue('这段草稿还没有发送。')
  await expect(answer).toHaveCSS('font-size', '18px')
  await page.reload()
  await expect(answer).toHaveCSS('font-size', '18px')
  await expect(input).toHaveCSS('font-size', '18px')
  await expect(page.locator('.user-bubble')).toHaveCSS('font-size', '18px')
  await capture(page, 'answer-large')
})

test('large type keeps essential actions within the available width', async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/sessions/') return route.fulfill({ json: { items: [], total: 0 } })
    return url.pathname.startsWith('/api/') ? route.continue({ url: fixture + url.pathname + url.search }) : route.continue()
  })
  await page.goto('/')
  await expect(page.getByRole('textbox', { name: '消息', exact: true })).toBeVisible()
  await capture(page, 'welcome')
  await openSettings(page, '外观')
  await page.getByRole('radio', { name: '大号', exact: true }).check()
  await page.getByRole('button', { name: '返回会话', exact: true }).click()
  const overflow = async (selector: string) => page.locator(selector).evaluateAll(nodes =>
    nodes.filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 2).map(el => [el.className, el.scrollWidth - el.clientWidth]))
  for (const width of [1366, 1024, 900, 768, 390, 360, 320]) {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 960 })
    if (width < 768) await page.keyboard.press('Escape')
    await expect(page.locator('.task-choices > button')).toHaveCount(4)
    await page.evaluate(() => document.fonts.ready)
    await capture(page, 'welcome-large-' + width)
    expect(await overflow('.chat-area, .composer, .composer-toolbar, .task-choices, .task-choices > button'), 'Welcome ' + width).toEqual([])
    await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeInViewport()
  }
  await openSettings(page, '外观')
  for (const name of ['外观', '模型配置', '联网搜索', '记忆偏好', '关于']) {
    await selectSettings(page, name)
    await expect(page.locator('.settings-content .page-body')).toBeVisible()
    if (name === '联网搜索') await expect(page.locator('.research-settings fieldset')).toBeVisible()
    await capture(page, 'settings-320-' + name)
    expect.soft(await overflow('.settings-navigation, .settings-content .page, .settings-content .page-body, .theme-options, .size-options'), name).toEqual([])
  }
})
