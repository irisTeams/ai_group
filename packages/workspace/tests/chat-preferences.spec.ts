import { test, expect, type Page } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'
import { openSettings } from './helpers/settings'

async function completed(page: Page) {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.session.phase = 'done'
  data.snapshot.runs[0]!.status = 'done'
  return data
}

const leave = (page: Page) => page.getByRole('button', { name: '返回会话', exact: true }).click()
const field = (page: Page, label: string) => page.getByRole('spinbutton', { name: label + '（像素）' })

async function setPixels(page: Page, label: string, value: string) {
  const input = field(page, label)
  await input.fill(value)
  await input.press('Enter')
}

test('reading dimensions survive reload, fit narrow windows, and reset independently of interface size', async ({ page }) => {
  await page.setViewportSize({ width: 1540, height: 930 })
  await completed(page)
  await page.goto('/')
  const answer = page.locator('.final-answer .markdown-body')
  const scroll = page.locator('.messages-scroll')
  const draft = page.getByRole('textbox', { name: '消息', exact: true })
  await expect(answer).toHaveCSS('font-size', '16px')
  await draft.fill('未发送的草稿')
  await openSettings(page, '外观')
  const size = page.getByRole('slider', { name: '聊天字号' })
  await size.press('End')
  await expect(field(page, '聊天字号')).toHaveValue('28')
  await setPixels(page, '聊天字号', '20')
  await setPixels(page, '左右边距', '92')
  await page.getByRole('radio', { name: '紧凑' }).check()
  await expect(page.locator('.size-preview p')).toHaveCSS('font-size', '20px')
  await leave(page)
  await expect(draft).toHaveValue('未发送的草稿')
  await expect(draft).toHaveCSS('font-size', '20px')
  await page.reload()
  await expect(answer).toHaveCSS('font-size', '20px')
  await expect(page.locator('.user-bubble')).toHaveCSS('font-size', '20px')
  await expect(scroll).toHaveCSS('padding-left', '92px')
  await expect(scroll).toHaveCSS('padding-right', '92px')
  const bounds = (selector: string) => page.locator(selector).evaluate(el => {
    const frame = el.closest('.chat-area')!.getBoundingClientRect()
    const box = el.getBoundingClientRect()
    return [box.left - frame.left, frame.right - box.right]
  })
  expect(await bounds('.project-context-bar')).toEqual([92, 92])
  const [left, right] = await bounds('.conversation-content')
  expect(left).toBe(92)
  expect(right).toBeGreaterThanOrEqual(92)
  expect(right).toBeLessThanOrEqual(110)
  await page.getByRole('button', { name: '并排对比' }).click()
  await expect(page.locator('.comparison-item .markdown-body').first()).toHaveCSS('font-size', '20px')
  await page.setViewportSize({ width: 320, height: 780 })
  await page.keyboard.press('Escape')
  await openSettings(page, '外观')
  const preview = page.locator('.size-preview')
  const initial = await preview.boundingBox()
  await setPixels(page, '左右边距', '900')
  await setPixels(page, '聊天字号', '90')
  await expect(field(page, '左右边距')).toHaveValue('360')
  await expect(field(page, '聊天字号')).toHaveValue('28')
  expect((await preview.boundingBox())!.height).toBe(initial!.height)
  await leave(page)
  await expect(answer).toHaveCSS('font-size', '28px')
  await expect(scroll).toHaveCSS('padding-left', '20px')
  await expect(scroll).toHaveCSS('padding-right', '20px')
  await expect(page.locator('.send-button')).toBeInViewport()
  for (const selector of ['.chat-area', '.messages-scroll', '.conversation-content', '.composer', '.composer-toolbar']) {
    expect(await page.locator(selector).evaluate(el => el.scrollWidth - el.clientWidth), selector).toBeLessThanOrEqual(2)
  }
  await page.setViewportSize({ width: 1540, height: 930 })
  await expect(scroll).toHaveCSS('padding-left', '360px')
  await openSettings(page, '外观')
  await page.getByRole('button', { name: '恢复默认', exact: true }).click()
  await expect(field(page, '左右边距')).toHaveValue('')
  await leave(page)
  await page.reload()
  await expect(answer).toHaveCSS('font-size', '15px')
  await expect(scroll).toHaveCSS('padding-left', '32px')
  expect(await page.evaluate(() => localStorage.getItem('ai-group-reading'))).toBeNull()
})

test('knowledge selection and filtering preserve dialog and confirm button geometry', async ({ page }) => {
  await completed(page)
  const items = Array.from({ length: 12 }, (_, index) => ({
    id: 'kb-' + index, name: '资料库 ' + index, doc_count: index + 1, enabled: true,
  }))
  await page.route('**/api/knowledge/bases', route => route.fulfill({ json: { items } }))
  await page.goto('/')
  const dialog = page.getByRole('dialog', { name: '参考知识库' })
  const submit = dialog.locator('.submit-btn')
  for (const [width, height] of [[320, 580], [390, 844], [640, 360], [1300, 900]] as const) {
    await page.setViewportSize({ width, height })
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: '选择参考知识库' }).click()
    await expect(dialog).toBeVisible()
    const position = await submit.boundingBox()
    const frame = await dialog.boundingBox()
    expect(position!.y + position!.height).toBeLessThan(height)
    expect(frame!.x + frame!.width).toBeLessThanOrEqual(width)
    await dialog.getByRole('checkbox').first().check()
    await expect(submit).toHaveText('使用 1 个知识库')
    expect(await submit.boundingBox()).toEqual(position)
    const query = dialog.getByRole('searchbox')
    await query.fill('不存在')
    await expect(dialog.getByText('没有匹配的知识库')).toBeVisible()
    expect(await submit.boundingBox()).toEqual(position)
    expect(await dialog.boundingBox()).toEqual(frame)
    await query.clear()
    await dialog.getByRole('button', { name: '清空' }).click()
    await expect(submit).toHaveText('不使用知识库')
    expect(await submit.boundingBox()).toEqual(position)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
  }
})

test('history digests show the right call, do not move the answer and return keyboard focus', async ({ page }) => {
  const data = await completed(page)
  const message = data.session.messages!.at(-1)!
  message.metadata = { ...message.metadata, context: {
    summarized_history_rounds: [1, 2, 3, 7], compressed_history_messages: 5, omitted_history_messages: 12,
    omitted_history_images: 3, omitted_history_documents: 2, compressed_discussion_sections: 1,
    context_window: 8192, estimated_input_tokens: 5027, reserved_output_tokens: 2048, history_input_tokens: 3497,
  } }
  await page.goto('/')
  const trigger = page.getByRole('button', { name: '对话已压缩' })
  await expect(trigger).toBeVisible()
  await trigger.scrollIntoViewIfNeeded()
  const first = await trigger.boundingBox()
  await trigger.press('Enter')
  const details = page.getByRole('dialog', { name: '本次参考范围' })
  await expect(details).toContainText('第 1–3、7 轮使用了摘要')
  for (const value of ['12 条历史消息', '3 张历史图片', '2 份历史文档', '1 段发言', '8,192', '5,027', '2,048', '3,497']) {
    await expect(details).toContainText(value)
  }
  await page.keyboard.press('Escape')
  await expect(details).toHaveCount(0)
  await expect(trigger).toBeFocused()
  expect(await trigger.boundingBox()).toEqual(first)
  await page.reload()
  await expect(trigger).toBeVisible()
  expect(await page.locator('summary').evaluateAll(elements => elements.filter(el => {
    const style = getComputedStyle(el)
    return style.listStyleType !== 'none' && getComputedStyle(el, '::marker').content !== '""'
  }).length)).toBe(0)
})

test('a single sidebar control keeps focus, and filtering or changing participants does not move the picker', async ({ page }) => {
  await completed(page)
  await page.goto('/')
  const collapse = page.getByRole('button', { name: '收起侧栏', exact: true })
  const expand = page.getByRole('button', { name: '展开侧栏', exact: true })
  await expect(collapse).toHaveCount(1)
  await collapse.press('Enter')
  await expect(expand).toBeFocused()
  await expand.press('Enter')
  await expect(collapse).toBeFocused()
  const trigger = page.getByRole('button', { name: '选择模型', exact: true })
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 864 })
    if (width < 768) {
      await page.keyboard.press('Escape')
      await expect(expand).toBeFocused()
      await expand.press('Enter')
      await expect(collapse).toBeFocused()
      await page.getByRole('textbox', { name: '搜索会话', exact: true }).press('Escape')
      await expect(expand).toBeFocused()
      await trigger.press('Enter')
    } else await trigger.click()
    const menu = page.getByRole('dialog', { name: '模型选择' })
    const search = menu.getByRole('textbox', { name: '搜索可用模型' })
    const row = menu.locator('.picker-option').first()
    await expect(search).toBeFocused()
    await expect(menu).toBeInViewport({ ratio: 1 })
    await expect(row).toBeVisible()
    await expect(row).toHaveAttribute('aria-pressed', 'true')
    await expect(menu).not.toContainText('图片未开启')
    const start = await menu.boundingBox()
    const button = await trigger.boundingBox()
    if (width < 768) {
      await search.press('Tab')
      await expect(row).toBeFocused()
      await page.keyboard.press('Space')
    } else await row.click()
    await expect(row).toHaveAttribute('aria-pressed', 'false')
    expect(await menu.boundingBox()).toEqual(start)
    expect(await trigger.boundingBox()).toEqual(button)
    await row.click()
    await expect(row).toHaveAttribute('aria-pressed', 'true')
    await search.fill('不存在的连接')
    await expect(menu).toContainText('没有匹配的模型')
    expect(await menu.boundingBox()).toEqual(start)
    expect(await trigger.boundingBox()).toEqual(button)
    await search.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect(trigger).toBeFocused()
  }
})
