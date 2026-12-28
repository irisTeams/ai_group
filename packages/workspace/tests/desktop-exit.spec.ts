import { expect, test, type Page } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

async function prepareDesktop(page: Page, activeHere = false) {
  const data = await installLongConversation(page, 1)
  if (!activeHere) {
    data.session.is_discussing = false
    data.session.phase = 'done'
    data.snapshot.runs[0]!.status = 'done'
  }
  await page.addInitScript(() => {
    let closes = 0
    window.aiGroupDesktop = {
      platform: 'win32',
      getState: async () => ({ version: '0.4.0', maximized: false, focused: true, status: 'ready', error: '' }),
      onState: () => () => {},
      onCloseRequested: callback => {
        window.addEventListener('request-native-close', callback)
        return () => window.removeEventListener('request-native-close', callback)
      },
      minimize: async () => {}, maximize: async () => window.aiGroupDesktop!.getState(),
      close: async () => { document.documentElement.dataset.exitCount = String(++closes) },
      retry: async () => {}, openDataFolder: async () => '',
    }
  })
  await page.goto('/')
  await expect(page.locator('#startup')).toHaveCount(0)
  return page.getByRole('button', { name: '关闭窗口', exact: true })
}

async function nativeClose(page: Page) {
  await page.evaluate(() => window.dispatchEvent(new Event('request-native-close')))
}

test('one prompt protects work in another window and cancellation allows a fresh idle check', async ({ page }) => {
  const close = await prepareDesktop(page)
  let count = 0
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/sessions/activity', async route => {
    count++
    await gate
    await route.fulfill({ json: { active: count === 1 } })
  })
  await close.click()
  await expect.poll(() => count).toBe(1)
  await nativeClose(page)
  await nativeClose(page)
  release()
  const prompt = page.getByRole('dialog', { name: '结束讨论并退出？' })
  await expect(prompt).toBeVisible()
  await nativeClose(page)
  expect(count).toBe(1)
  await prompt.getByRole('button', { name: '取消' }).click()
  await expect(prompt).toBeHidden()
  await expect(page.locator('html')).not.toHaveAttribute('data-exit-count')
  await nativeClose(page)
  await expect(page.locator('html')).toHaveAttribute('data-exit-count', '1')
  expect(count).toBe(2)
})

test('a stalled status check offers an explicit exit instead of hanging or closing silently', async ({ page }) => {
  const close = await prepareDesktop(page)
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/sessions/activity', async route => {
    await gate
    await route.abort().catch(() => {})
  })
  await close.click()
  const prompt = page.getByRole('dialog', { name: '退出应用？' })
  try {
    await expect(prompt).toContainText('无法确认其他会话', { timeout: 3500 })
    await expect(page.locator('html')).not.toHaveAttribute('data-exit-count')
    await prompt.getByRole('button', { name: '退出应用' }).click()
    await expect(page.locator('html')).toHaveAttribute('data-exit-count', '1')
  } finally { release() }
})

test('a visible live run asks immediately without waiting for the status API', async ({ page }) => {
  const close = await prepareDesktop(page, true)
  let count = 0
  await page.route('**/api/sessions/activity', route => {
    count++
    return route.fulfill({ json: { active: false } })
  })
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeVisible()
  await close.click()
  const prompt = page.getByRole('dialog', { name: '结束讨论并退出？' })
  await expect(prompt).toBeVisible()
  await prompt.getByRole('button', { name: '退出应用' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-exit-count', '1')
  expect(count).toBe(0)
})
