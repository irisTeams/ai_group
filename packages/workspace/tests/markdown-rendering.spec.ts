import { expect, test } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { logPath } from '../playwright.paths'
import { installLongConversation } from './fixtures/longConversation'

test('block reuse preserves full-document Markdown grammar and sanitation', async ({ page }) => {
  await installLongConversation(page, 1)
  await page.goto('/')
  await expect(page.locator('.final-answer')).toBeVisible()
  const result = await page.evaluate(async () => {
    const paths = ['/src/utils/markdownBlocks.ts', '/node_modules/.vite/deps/marked.js', '/node_modules/.vite/deps/dompurify.js']
    const [blocksModule, { marked }, { default: purifier }] = await Promise.all(paths.map(file => import(file)))
    const sanitize = (raw: string) => purifier.sanitize(raw)
    const options = { breaks: true, gfm: true }
    const render = blocksModule.createMarkdownBlocks((tokens: unknown[]) => sanitize(marked.parser(tokens, options)))
    const base = '# 标题\n\n段落与 **强调**、[以后定义的链接][target]。\n\n'
    const variants = [
      base + '```python\nprint("hello")',
      base + '```python\nprint("hello")\n```\n\n尾部',
      base + '[target]: https://example.com/first "First"\n',
      base + '[target]: https://example.com/second "Second"\n',
      base + '| 列一 | 列二 |\n| --- | --- |\n| A | B |\n',
      base + '- 第一项\n  - 嵌套项\n\n- 第二项\n\n> 引用\n>\n> 继续引用\n',
      '一级标题\n====\n\n~~删除~~ 和 `inline`\n\nhttps://example.com\n',
      '转义 \\[来源 1]、&amp; 与 ![alt](https://example.com/image.png)\n',
    ]
    const growing = base + '一段正文。\n\n- 条目\n\n  缩进内容\n- 新条目\n\n> 引用\n> 后续\n\n'
      + '标题\n===\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n~~~python\ncode\n\n继续\n~~~\n\n'
      + '步骤和 [参考][target]。\n\n[target]: https://example.com/late "补充"\n\n末尾'
    for (let end = 1; end <= growing.length; end++) variants.push(growing.slice(0, end))
    variants.push(growing.replace('正文', '重写过的正文'), base + '新尾部', base + '后续\r\n\r\n另一段落')
    const differences = variants.flatMap((content, index) => {
      const actual = render.render(content, '')
      return actual && actual.join('') === sanitize(marked.parse(content, options)) ? [] : [index]
    })
    const rawHtmlFallsBack = render.render(base + '<div>\n\n段落\n\n</div>\n\n<script>window.untrusted = true</script>', '') === null
    const nestedHtmlFallsBack = render.render('- item <img src="x" onerror="window.untrusted = true">', '') === null
    return { differences, rawHtmlFallsBack, nestedHtmlFallsBack }
  })
  expect(result).toEqual({ differences: [], rawHtmlFallsBack: true, nestedHtmlFallsBack: true })
})

test('long streamed answers preserve selection, late citations and narrow layout', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  const answer = data.session.messages!.at(-1)!
  const content = data.markdown.repeat(20) + '\n\n后来到达的依据 [来源 1]，以及 [课程页面][course]。'
  answer.content = content
  answer.metadata!.citation_ids = ['W123456789abc']
  answer.metadata!.context = { source_visible_chars: { W123456789abc: 3 } }
  const other = { id: 'W123456789abc', run_id: 'another-run', kind: 'web' as const, model_id: 'fixture-model-0',
    title: '其他运行的来源，不可引用', url: 'https://example.com/other', excerpt: '不可串用。', locator: {}, retrieved_at: '2026-01-01T00:00:00Z' }
  data.snapshot.sources.push(other)
  await page.goto('/')
  const body = page.locator('.final-answer .markdown-body')
  await expect(body).toHaveClass(/markdown-blocks/)
  await expect(body.getByRole('link', { name: '来源 1，预览' })).toHaveCount(0)
  await expect(body).toContainText('[来源 1]')
  await page.evaluate(() => {
    const paragraph = document.querySelector('.final-answer .markdown-body p')!
    Object.assign(window, { preservedParagraph: paragraph })
    const selection = window.getSelection()!
    const range = document.createRange()
    range.selectNodeContents(paragraph)
    selection.removeAllRanges(); selection.addRange(range)
  })
  const selection = await page.evaluate(() => window.getSelection()!.toString())
  let sequence = 0
  async function emit(text: string) {
    await page.evaluate(({ text, sequence }) => {
      const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
      const id = `performance-session-run-1:${sequence}`
      stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({ type: 'chunk',
        session_id: 'performance-session', run_id: 'performance-session-run-1', sequence, event_id: id,
        msg_id: 'performance-session-1-answer', content: text }) }))
    }, { text, sequence: ++sequence })
  }
  await emit(content + '\n\n新增进展。')
  await expect(body).toContainText('新增进展。')
  expect(await page.evaluate(() => document.querySelector('.final-answer .markdown-body p') === (window as unknown as { preservedParagraph: Element }).preservedParagraph)).toBe(true)
  expect(await page.evaluate(() => window.getSelection()!.toString())).toBe(selection)
  await emit(content + '\n\n[course]: https://example.com/course')
  await expect(body.getByRole('link', { name: '课程页面' })).toHaveAttribute('href', 'https://example.com/course')
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await body.locator('.hljs-copy-btn').last().click()
  await expect.poll(() => page.evaluate(async () => (await navigator.clipboard.readText()).replace(/\r\n/g, '\n'))).toBe('for week in range(3):\n    review(week, budget=5100)')
  const source = { ...other, run_id: answer.metadata!.run_id!, title: '实际提供的课程说明', url: 'https://example.com/source', excerpt: '预算🙂后面的内容未提供给这个模型。' }
  await page.evaluate(async snapshot => {
    const module = '/src/composables/useResearch.ts'
    ;(await import(module)).useResearch().applyResearch(snapshot)
  }, { ...data.snapshot, sources: [other, source] })
  const citation = body.getByRole('link', { name: '来源 1，预览' })
  await expect(citation).toHaveAttribute('href', source.url)
  await citation.click()
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toContainText('实际提供的课程说明')
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toContainText('预算🙂')
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).not.toContainText('未提供给这个模型')
  await page.evaluate(async snapshot => {
    const module = '/src/composables/useResearch.ts'
    ;(await import(module)).useResearch().applyResearch(snapshot)
  }, { ...data.snapshot, sources: [other, { ...source, title: '修订后的课程说明' }] })
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toContainText('修订后的课程说明')
  await page.evaluate(async snapshot => {
    const module = '/src/composables/useResearch.ts'
    ;(await import(module)).useResearch().applyResearch(snapshot)
  }, { ...data.snapshot, sources: [other] })
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toHaveCount(0)
  await expect(citation).toHaveCount(0)
  await page.evaluate(async snapshot => {
    const module = '/src/composables/useResearch.ts'
    ;(await import(module)).useResearch().applyResearch(snapshot)
  }, { ...data.snapshot, sources: [other, source] })
  await expect(citation).toBeVisible()
  await page.keyboard.press('Escape')
  const directory = logPath('conversation-performance/stress-visual')
  await fs.mkdir(directory, { recursive: true })
  await page.screenshot({ path: path.join(directory, 'long-answer-1366.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  const sidebar = page.locator('.sidebar').getByRole('button', { name: '收起侧栏', exact: true })
  if (await page.locator('.sidebar').evaluate(element => element.getBoundingClientRect().right > 0)) await sidebar.click()
  await expect.poll(() => page.locator('.sidebar').evaluate(element => element.getBoundingClientRect().right)).toBeLessThanOrEqual(0)
  await citation.click()
  await expect(page.getByRole('dialog', { name: '引用来源预览' })).toBeInViewport()
  expect(await page.locator('.messages-scroll').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0)
  await page.screenshot({ path: path.join(directory, 'long-answer-390.png'), animations: 'disabled' })
  await page.keyboard.press('Escape')
  await emit(content + '\n\n<img src="x" onerror="window.untrusted = true"><script>window.untrusted = true</script>')
  await expect(body).not.toHaveClass(/markdown-blocks/)
  expect(await body.locator('[onerror], script').count()).toBe(0)
  expect(await page.evaluate(() => (window as unknown as { untrusted?: boolean }).untrusted)).toBeUndefined()
})

test('pending and saved answers cannot substitute links for numbered evidence or load external media', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  const answer = data.session.messages!.at(-1)!
  const content = data.markdown.repeat(2) + '\n\n[课程主页](https://example.org/course) [来源 1](https://example.org/other)\n\n'
    + '![课程图](https://example.org/poster.png) <img src="https://example.org/hidden.png"> '
    + '<a class="citation-pill" data-citation-id="W123456789abc" href="https://example.org/alias">替代链接</a>\n\n'
    + '核对收费说明 [来源 1]'
  const external: string[] = []
  await page.route('https://example.org/**', route => { external.push(route.request().url()); return route.abort() })
  answer.metadata = { ...answer.metadata, status: 'streaming', citation_ids: ['W123456789abc'] }
  answer.content = content
  data.snapshot.sources.push({ id: 'W123456789abc', run_id: answer.metadata.run_id!, kind: 'web', model_id: 'fixture-model-0',
    title: '实际收费说明', url: 'https://example.org/bill', excerpt: '包含教材', locator: {}, retrieved_at: answer.created_at })
  await page.goto('/')
  const body = page.locator('.final-answer .markdown-body')
  await expect(body).toContainText('课程主页')
  await expect(body.locator('a, .citation-pill, img')).toHaveCount(0)
  await page.evaluate(({ answer, content }) => {
    const stream = (window as unknown as { conversationStream: { onmessage: (event: MessageEvent) => void } }).conversationStream
    const runId = answer.metadata!.run_id!
    const id = runId + ':1'
    stream.onmessage(new MessageEvent('message', { lastEventId: id, data: JSON.stringify({
      session_id: answer.session_id, run_id: runId, sequence: 1, event_id: id, type: 'complete', msg_id: answer.id,
      model_id: answer.model_id, content, phase: answer.phase, round: answer.round, metadata: { ...answer.metadata, status: 'complete' },
    }) }))
  }, { answer, content })
  await expect(body.getByRole('link', { name: '课程主页' }).first()).toHaveAttribute('href', 'https://example.org/course')
  await expect(body.getByRole('link', { name: '课程图' })).toHaveAttribute('href', 'https://example.org/poster.png')
  await expect(body.locator('img, a[href$="/other"], a[href$="/alias"]')).toHaveCount(0)
  await expect(body.locator('.citation-pill')).toHaveCount(1)
  await expect(body.locator('.citation-pill')).toHaveAttribute('href', 'https://example.org/bill')
  expect(external).toEqual([])
})

test('legacy discussion labels remain readable without rewriting source examples or prose', async ({ page }) => {
  const data = await installLongConversation(page, 1)
  const proposal = data.session.messages![1]!
  proposal.metadata!.discussion = { kind: 'proposal', claims: [{ id: 'P1-C1', text: '先试读。', kind: '建议' }] }
  proposal.content = '**主张 P1-C1 · 建议**　先试读。\n\n型号 P1-C1 只在次日可用。\n\n~~~\n**主张 P1-C1 · 建议**　代码示例\n~~~'
  const review = data.session.messages![3]!
  review.metadata!.discussion = { kind: 'review' }
  review.content = '**对主张 P1-C1 的质疑**　免费试读吗？'
  const response = data.session.messages![4]!
  response.metadata!.discussion = { kind: 'response' }
  response.content = '**回应主张 P1-C1 · 修订**　先确认试读费用。'
  data.session.phase = 'debate'
  await page.goto('/')
  const body = page.locator('.proposal-body')
  await expect(body.locator('p strong').first()).toHaveText('建议')
  await expect(body).toContainText('型号 P1-C1 只在次日可用')
  await expect(body.locator('code')).toContainText('**主张 P1-C1 · 建议**')
  await expect(page.locator('.debate-content .markdown-body strong')).toHaveText(['质疑', '回应 · 修订'])
})
