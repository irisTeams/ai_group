import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { installLongConversation } from './fixtures/longConversation'

for (const theme of ['light', 'dark']) {
  test(`actionable failure reasons and budget skips remain distinct in ${theme}`, async ({ page }) => {
    const data = await installLongConversation(page, 1)
    data.session.is_discussing = false
    data.session.phase = 'failed'
    data.session.messages = data.session.messages!.slice(0, 2)
    const answer = data.session.messages[1]!
    answer.phase = 'chat'
    answer.content = '已收到的可用正文。'
    await page.addInitScript(value => localStorage.setItem('ai-group-theme', value), theme)
    for (const [code, label, detail] of [
      ['budget_exceeded', '预算跳过', '已为其他模型和汇总保留额度，本次未调用。'],
      ['reasoning_only', '未生成正文', '模型只返回思考内容，请调整输出上限。'],
      ['authentication', '密钥无效', '请在模型配置中更新密钥。'],
      ['timeout', '请求超时', '模型请求超时，请稍后重试。'],
    ]) {
      answer.metadata = { ...answer.metadata, status: 'failed', error_code: code, error: detail }
      await page.goto('/')
      const status = page.locator('.text-answer').getByRole('status')
      await expect(status).toContainText(label!)
      await expect(status).toContainText(detail!)
      await expect(status.locator('.status-ring.running')).toHaveCount(0)
      await expect(page.locator('.assistant-bubble')).toContainText(answer.content)
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    }
  })
}

for (const width of [1366, 390]) {
  test(`unfinished answers explain their state at ${width}px`, async ({ page }) => {
    const data = await installLongConversation(page, 1)
    data.session.is_discussing = false
    data.session.phase = 'cancelled'
    data.snapshot.runs[0]!.status = 'cancelled'
    for (const message of data.session.messages!) message.content = message.type === 'user'
      ? '在当前预算内，比较两种学习安排。' : '先核对每周可用时间，再确定课程和复盘安排。'
    const messages = data.session.messages!
    messages[1]!.metadata!.status = 'failed'
    messages[3]!.metadata!.status = 'cancelled'
    messages[4]!.metadata!.status = 'interrupted'
    messages[4]!.metadata!.discussion = { kind: 'response' }
    messages[5]!.metadata!.status = 'cancelled'
    await page.goto('/')
    await expect(page.locator('.conversation-round')).toHaveCount(1)
    await page.setViewportSize({ width, height: width === 390 ? 844 : 960 })
    if (width === 390) {
      // The mobile drawer overlays the header. Escape is its supported close action.
      await page.keyboard.press('Escape')
      await expect.poll(() => page.locator('.sidebar').evaluate(element => element.getBoundingClientRect().right)).toBeLessThanOrEqual(0)
    }
    const proposals = page.locator('.proposal-workbench')
    await expect(proposals.getByRole('button', { name: /研究模型甲.*生成失败/ })).toBeVisible()
    await expect(proposals.getByRole('status')).toContainText('本条未完成')
    await proposals.getByRole('button', { name: '研究模型乙', exact: true }).click()
    await expect(proposals.getByRole('status')).toHaveCount(0)
    await proposals.getByRole('button', { name: /研究模型甲.*生成失败/ }).click()
    const reviews = page.locator('.debate-entry')
    await expect(reviews.nth(0).locator('summary')).toContainText('已停止')
    await expect(reviews.nth(1).locator('summary')).toContainText('回应质疑已中断')
    await reviews.nth(1).locator('summary').focus()
    await page.keyboard.press('Enter')
    await expect(reviews.nth(1).getByRole('status')).toContainText('服务已重启')
    const answer = page.locator('.final-answer')
    await expect(answer.getByRole('status')).toContainText('已保留停止前的内容')
    await expect(answer.locator('.final-meta .status-ring.success')).toHaveCount(0)
    await page.locator('.messages-scroll').evaluate(element => { element.scrollTop = 0 })
    expect(await page.locator('.messages-scroll').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0)
    const directory = logPath('lifecycle-ui')
    await fs.mkdir(directory, { recursive: true })
    await page.screenshot({ path: path.join(directory, `status-${width}.png`), animations: 'disabled' })
    if (width === 390) {
      await answer.scrollIntoViewIfNeeded()
      await page.screenshot({ path: path.join(directory, 'status-390-answer.png'), animations: 'disabled' })
    }
  })
}

test('only a completed aggregation displays a success indicator', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.session.phase = 'done'
  data.snapshot.runs[0]!.status = 'done'
  for (const status of ['complete', 'failed', 'cancelled', 'interrupted', 'streaming', undefined]) {
    data.session.messages!.at(-1)!.metadata!.status = status
    await page.goto('/')
    await expect(page.locator('.final-answer')).toBeVisible()
    await expect(page.locator('.final-meta .status-ring.success')).toHaveCount(status === 'complete' ? 1 : 0)
    await expect(page.locator('.final-answer .message-status')).toHaveCount(
      ['failed', 'cancelled', 'interrupted'].includes(status || '') ? 1 : 0)
  }
})

test('single-model interrupted content remains readable with recovery guidance', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.session.phase = 'interrupted'
  data.session.messages = data.session.messages!.slice(0, 2)
  const answer = data.session.messages[1]!
  answer.phase = 'chat'
  answer.metadata!.status = 'interrupted'
  answer.content = '重启前已保存的回答内容。'
  data.snapshot.runs[0]!.status = 'interrupted'
  data.snapshot.runs[0]!.mode = 'single'
  await page.goto('/')
  await expect(page.locator('.text-answer').getByRole('status')).toContainText('已中断')
  await expect(page.locator('.assistant-bubble')).toContainText(answer.content)
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible()
})
