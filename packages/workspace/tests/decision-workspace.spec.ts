import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'

const base = 'http://127.0.0.1:18003'
const artifacts = logPath('decision-workspace')

test('independent knowledge selection, synthesis, comparison, follow-up and solo mode', async ({ page, request }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    return url.pathname.startsWith('/api/') ? route.continue({ url: base + url.pathname + url.search }) : route.continue()
  })
  const kb = await request.post(base + '/api/knowledge/bases', { data: { name: '费用说明与课程表' } })
  expect(kb.status()).toBe(201)
  const kbId = (await kb.json()).id as string
  const upload = await request.post(base + '/api/knowledge/bases/' + kbId + '/upload', {
    multipart: { file: { name: 'fees.txt', mimeType: 'text/plain', buffer: Buffer.from('课程费用为 4173 元，是否包含材料尚待确认。') } },
  })
  expect(upload.status()).toBe(202)
  await expect.poll(async () => (await (await request.get(base + '/api/knowledge/bases/' + kbId + '/documents')).json()).items[0].stage).toBe('ready')
  const opened = await request.post(base + '/api/sessions/', { data: { title: '课程费用决策', model_ids: ['fixture-model-0', 'fixture-model-1'] } })
  const sessionId = (await opened.json()).id as string
  await fs.mkdir(artifacts, { recursive: true })
  const screenshot = (name: string) => page.screenshot({ path: path.join(artifacts, name + '.png'), animations: 'disabled' })
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  try {
    await page.goto('/')
    await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
    const input = page.getByRole('textbox', { name: '消息', exact: true })
    await expect(page.getByRole('button', { name: /^决策建议/ })).toHaveAttribute('aria-pressed', 'true')
    await screenshot('welcome')
    const knowledge = button('选择参考知识库')
    await knowledge.click()
    const picker = page.getByRole('dialog', { name: '参考知识库' })
    await picker.getByRole('checkbox', { name: /费用说明与课程表/ }).check()
    await screenshot('knowledge')
    await button('使用 1 个知识库').click()
    await button('选择模型').click()
    await button('由研究模型乙汇总').click()
    await screenshot('participants')
    await button('完成').click()
    await input.fill('本轮校验质疑回应：请比较课程费用并建议是否报名。')
    const start = page.waitForResponse(r => r.url().endsWith('/api/discussion/start'))
    await button('发送消息').click()
    const accepted = await start
    expect(accepted.status()).toBe(202)
    expect(accepted.request().postDataJSON()).toMatchObject({ chief_judge_id: 'fixture-model-1',
      task_intent: 'decision', knowledge_base_ids: [kbId], web_search: false })
    await expect(page.getByRole('button', { name: /查看讨论过程/ })).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('.final-meta')).toContainText('研究模型乙')
    await expect(page.locator('.final-answer')).toContainText('材料费用')
    await expect(page.locator('.proposal-workbench')).toHaveCount(0)
    await expect(page.locator('.document-research')).toContainText('1 个文档片段')
    await screenshot('result')
    await button('并排对比').click()
    await expect(page.locator('.comparison-item')).toHaveCount(2)
    await page.locator('.model-comparison').scrollIntoViewIfNeeded()
    await screenshot('compare')
    await button('退出对比').click()
    await button('查看 2 项质疑与回应').click()
    await expect(page.locator('.thread')).toHaveCount(2)
    await expect(page.locator('.thread').first()).toContainText('是否包含材料费用')
    await input.fill('先保留这条草稿。')
    await button('追问这一点').first().click()
    await expect(input).toHaveValue(/^先保留这条草稿。\n\n请重新检验/)
    await expect(page.locator('.conversation-round')).toHaveCount(1)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.keyboard.press('Escape')
    await page.locator('.thread').first().scrollIntoViewIfNeeded()
    await screenshot('threads-mobile')
    expect(await page.locator('.messages-scroll').evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0)
    await page.setViewportSize({ width: 1366, height: 960 })
    await page.reload()
    await expect(page.locator('.final-meta')).toContainText('研究模型乙')
    await expect(knowledge).toContainText('1')
    await knowledge.click()
    await picker.getByRole('button', { name: '清空' }).click()
    await button('不使用知识库').click()
    await button('选择模型').click()
    await page.locator('.picker-option').filter({ hasText: '研究模型甲' }).click()
    await button('完成').click()
    await expect(page.locator('.composer-caption')).toContainText('仅选中 1 个模型')
    await input.fill('继续分析，不带资料。')
    const single = page.waitForResponse(r => r.url().endsWith('/api/chat/send'))
    await button('发送消息').click()
    const solo = await single
    expect(solo.status()).toBe(202)
    expect(solo.request().postDataJSON()).toMatchObject({ knowledge_base_ids: [], model_id: 'fixture-model-1' })
    await expect(button('发送消息')).toBeVisible({ timeout: 30_000 })
    expect(errors).toEqual([])
  } finally {
    await request.delete(base + '/api/sessions/' + sessionId)
    await request.delete(base + '/api/knowledge/bases/' + kbId)
  }
})
