import { expect, test } from '@playwright/test'
import { installLongConversation } from './fixtures/longConversation'

test('historical source omissions distinguish web evidence from attached files', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  data.session.is_discussing = false
  data.session.phase = 'done'
  data.snapshot.runs[0]!.status = 'done'
  data.session.messages = data.session.messages!.filter(message => message.type === 'user' || message.phase === 'aggregation')
  const answer = data.session.messages[1]!
  answer.metadata = { ...answer.metadata, source_ids: ['W000000000001'], context: {
    omitted_source_ids: ['W000000000002', 'D000000000003'], truncated_source_ids: ['W000000000001'],
    attachments: [{ id: 'plan', name: '规划.pdf', mode: 'full', coverage: 'complete', warnings: [] }],
  } }
  for (const [id, kind] of [['W000000000001', 'web'], ['W000000000002', 'web'], ['D000000000003', 'document']] as const) {
    data.snapshot.sources.push({ id, kind, run_id: data.snapshot.runs[0]!.id, model_id: 'fixture-model-0',
      title: '合成参考资料', excerpt: '测试正文', url: '', locator: {}, retrieved_at: new Date().toISOString() })
  }
  await page.goto('/')
  const selection = page.locator('.evidence-selection')
  await expect(selection.locator('summary')).toHaveText('参考资料 · 使用 1 条')
  await expect(selection.locator('p').first()).not.toBeVisible()
  await selection.locator('summary').click()
  await expect(selection).toContainText('1 条网页检索结果、1 条知识库片段未发送给模型')
  await expect(selection).toContainText('1 条资料仅提供了节选')
  await page.locator('.attachment-reading summary').click()
  await expect(page.locator('.attachment-reading')).toContainText('全文已提供')
  await expect(page.getByText('部分资料因上下文预算未提供给此模型；引用仅匹配实际提供的资料。')).toHaveCount(0)
  await page.getByRole('button', { name: /切换.*深色|深色模式/ }).click()
  await expect(selection).toBeVisible()
})

test('stop failure allows retry and a reloaded cancelling run cannot be stopped twice', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  let calls = 0
  await page.route('**/api/discussion/cancel/**', route => {
    calls++
    return route.fulfill({ status: 503, json: { detail: 'Temporary synthetic error' } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '停止生成', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('服务暂时不可用，请稍后重试')
  await expect(page.locator('body')).not.toContainText('Temporary synthetic error')
  await expect(page.getByRole('button', { name: '停止生成', exact: true })).toBeEnabled()
  expect(calls).toBe(1)
  data.snapshot.runs[0]!.status = 'cancelling'
  await page.reload()
  await expect(page.getByRole('button', { name: '正在停止', exact: true })).toBeDisabled()
  expect(calls).toBe(1)
})
