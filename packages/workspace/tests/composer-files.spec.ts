import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs/promises'
import { logPath } from '../playwright.paths'

const fixture = 'http://127.0.0.1:18003'
const screenshots = logPath('composer-files')

test.beforeEach(async ({ page }) => {
  await fs.mkdir(screenshots, { recursive: true })
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    return route.continue({ url: fixture + url.pathname + url.search })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  await expect(page.locator('input[type=file]')).toHaveAttribute('accept', /\.txt/)
  await page.locator('#message-input').fill('保留这段草稿和选区')
})

async function pasteFiles(page: Page, names: string[], itemsOnly = false) {
  return page.locator('#message-input').evaluate((input, options) => {
    const data = new DataTransfer()
    data.setData('text/plain', 'C:\\example\\不要插入路径.txt')
    for (const name of options.names) data.items.add(new File(['内容 ' + name], name, { type: 'text/plain' }))
    const event = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: data })
    if (options.itemsOnly) Object.defineProperty(event, 'clipboardData', {
      value: { items: data.items, files: [], types: data.types },
    })
    input.dispatchEvent(event)
    return event.defaultPrevented
  }, { names, itemsOnly })
}

test('browser file drop uses actual disk contents and regular text still uses native editing', async ({ page }, info) => {
  const input = page.locator('#message-input')
  const names = ['报名计划 2027.md', '收费说明（修订版）.txt']
  const files = names.map(name => info.outputPath(name))
  await Promise.all(files.map((file, index) => fs.writeFile(file, '阅览费用是 ' + (index ? 178 : 126) + ' 元。')))
  const cdp = await page.context().newCDPSession(page)
  const box = (await input.boundingBox())!
  const drag = { x: box.x + 30, y: box.y + 22, data: { items: [], files, dragOperationsMask: 1 } }
  await cdp.send('Input.dispatchDragEvent', { ...drag, type: 'dragEnter' })
  await cdp.send('Input.dispatchDragEvent', { ...drag, type: 'dragOver' })
  await expect(page.locator('.composer-drop-overlay')).toBeVisible()
  expect(await input.boundingBox()).toEqual(box)
  await cdp.send('Input.dispatchDragEvent', { ...drag, type: 'drop' })
  await cdp.detach()
  await expect(page.locator('.composer-drop-overlay')).toHaveCount(0)
  await expect(page.locator('.attachment-open:enabled')).toHaveCount(2)
  await expect(input).toHaveValue('保留这段草稿和选区')
  const edit = await input.evaluate(node => {
    const data = new DataTransfer()
    data.setData('text/plain', '普通文字')
    const paste = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: data })
    const drop = new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: data })
    node.dispatchEvent(paste)
    node.dispatchEvent(drop)
    return [paste.defaultPrevented, drop.defaultPrevented]
  })
  expect(edit).toEqual([false, false])
  await page.getByRole('button', { name: '预览 ' + names[1] }).click()
  await expect(page.getByRole('dialog')).toContainText('阅览费用是 178 元')
  await page.keyboard.press('Escape')
  for (const name of names) await page.getByRole('button', { name: '移除 ' + name }).click()
  await expect(page.locator('.attachment-tray')).toHaveCount(0)
})

test('clipboard files take precedence over paths, support item-only pastes and preserve selected text', async ({ page }) => {
  const input = page.locator('#message-input')
  await input.evaluate(el => (el as HTMLTextAreaElement).setSelectionRange(1, 4))
  let uploads = 0
  page.on('request', request => { if (new URL(request.url()).pathname === '/api/attachments' && request.method() === 'POST') uploads++ })
  expect(await pasteFiles(page, ['报价.txt', '时限.md'])).toBe(true)
  expect(await pasteFiles(page, ['回执.txt'], true)).toBe(true)
  await expect(page.locator('.attachment-open:enabled')).toHaveCount(3)
  expect(uploads).toBe(3)
  await expect(input).toHaveValue('保留这段草稿和选区')
  expect(await input.evaluate(el => [(el as HTMLTextAreaElement).selectionStart, (el as HTMLTextAreaElement).selectionEnd])).toEqual([1, 4])
  await expect(page.locator('.attachment-copy small').first()).toHaveText(/^TXT · \d+ B$/)
  await page.getByRole('button', { name: '预览 回执.txt' }).click()
  await expect(page.getByRole('dialog')).toContainText('内容 回执.txt')
  await page.keyboard.press('Escape')
  await page.locator('.attachment-tray .attachment-remove').first().click()
  await expect(page.locator('.attachment-open:enabled')).toHaveCount(2)
})

test('one row of six attachments stays clear of navigation and the message editor at four widths', async ({ page }) => {
  const names = ['第一份文件.txt', '课程安排-报名须知-最新版-确认后更新-请阅读所有文件.md', '确认.txt', '新方案.md', '日期.txt', '最后报价.txt']
  await pasteFiles(page, names.slice(0, 1))
  const cards = page.locator('.attachment-chip')
  const input = page.locator('#message-input')
  await expect(page.locator('.attachment-open:enabled')).toHaveCount(1)
  const before = (await input.boundingBox())!
  await pasteFiles(page, names.slice(1))
  await expect(page.locator('.attachment-open:enabled')).toHaveCount(6)
  const after = (await input.boundingBox())!
  expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(1)
  const left = page.getByRole('button', { name: '查看前面的附件' })
  const right = page.getByRole('button', { name: '查看后面的附件' })
  const overlap = () => page.locator('.attachment-tray').evaluate(parent => {
    const items = [...parent.querySelectorAll('.attachment-chip')].map(el => el.getBoundingClientRect())
    const track = parent.querySelector('.composer-attachments')!.getBoundingClientRect()
    const fully = items.filter(card => card.left >= track.left - 1 && card.right <= track.right + 1)
    const cropped = items.filter(card => card.left < track.right - 1 && card.right > track.left + 1 && !fully.includes(card))
    const controls = [...parent.querySelectorAll('.rail-control')].map(el => el.getBoundingClientRect())
    return { rows: new Set(items.map(item => item.top)).size, partial: cropped.length,
      visible: fully.length, covered: controls.some(control => fully.some(card => card.right > control.left && card.left < control.right)),
      overflow: document.documentElement.scrollWidth > innerWidth }
  })

  for (const [width, count] of [[1366, 3], [640, 2], [390, 1], [320, 1]] as const) {
    await page.setViewportSize({ width, height: 800 })
    if (width === 640) {
      const collapse = page.locator('.sidebar').getByRole('button', { name: '收起侧栏' })
      if (await collapse.isVisible()) await collapse.click()
    }
    await expect.poll(overlap).toEqual({ rows: 1, partial: 0, visible: count, covered: false, overflow: false })
    for (let i = 0; i < 6 && await left.isEnabled(); i++) await left.click()
    await expect(left).toBeDisabled()
    await expect(cards.first()).toBeInViewport({ ratio: 0.99 })
    const editor = await input.boundingBox()
    await page.screenshot({ path: logPath('composer-files', 'attachments-' + width + '.png'), animations: 'disabled' })
    for (let i = 0; i < 6 && await right.isEnabled(); i++) await right.click()
    await expect(right).toBeDisabled()
    await expect(cards.last()).toBeInViewport({ ratio: 0.99 })
    expect(await input.boundingBox()).toEqual(editor)
  }
  await page.getByRole('button', { name: '移除 最后报价.txt' }).click()
  await expect(cards).toHaveCount(5)
  await expect(cards.last()).toBeInViewport({ ratio: 0.99 })
})

test('the editor grows with a draft, caps long pastes and shrinks without moving the toolbar on one line', async ({ page }) => {
  const draft = page.getByLabel('消息', { exact: true })
  const size = () => draft.evaluate(el => el.getBoundingClientRect().height)
  const toolbar = page.locator('.composer-toolbar')
  const initial = await size()
  const top = (await toolbar.boundingBox())!.y
  await draft.fill('一段普通问题。')
  expect(Math.abs((await toolbar.boundingBox())!.y - top)).toBeLessThan(1)
  await draft.fill('第一行\n第二行\n第三行')
  expect(await size()).toBeGreaterThan(initial + 10)
  await draft.fill('超长粘贴的文字。'.repeat(500))
  expect(await size()).toBe(208)
  expect(await draft.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true)
  await draft.fill('')
  expect(await size()).toBe(initial)
  expect(Math.abs((await toolbar.boundingBox())!.y - top)).toBeLessThan(1)
})
