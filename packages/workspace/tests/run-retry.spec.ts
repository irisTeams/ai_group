import { expect, test } from '@playwright/test'

test('lost start response can be retried after reload without another run or model call', async ({ page }) => {
  const fixture = 'http://127.0.0.1:18003'
  const attempts: { request_id: string; session_id: string }[] = []
  let accepted: { run_id: string; session_id: string } | undefined
  let loseFirstResponse = true
  let holdCreationList = false
  let creationListWaiting = false
  let releaseCreation!: () => void
  const creationGate = new Promise<void>(resolve => { releaseCreation = resolve })
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (!url.pathname.startsWith('/api/')) return route.continue()
    const target = fixture + url.pathname + url.search
    if (url.pathname === '/api/sessions/' && route.request().method() === 'POST') {
      const response = await route.fetch({ url: target })
      holdCreationList = true
      await route.fulfill({ response })
      return
    }
    if (url.pathname === '/api/sessions/' && route.request().method() === 'GET' && holdCreationList) {
      holdCreationList = false
      creationListWaiting = true
      await creationGate
    }
    if (url.pathname === '/api/discussion/start') {
      attempts.push(route.request().postDataJSON())
      if (loseFirstResponse) {
        loseFirstResponse = false
        const response = await route.fetch({ url: target })
        expect(response.status()).toBe(202)
        accepted = await response.json()
        await route.abort('failed')
        return
      }
    }
    await route.continue({ url: target })
  })
  await page.goto('/')
  await page.getByRole('button', { name: /新建会话/ }).click()
  await expect.poll(() => creationListWaiting).toBe(true)
  await expect(page.getByLabel('消息', { exact: true })).toBeDisabled()
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeDisabled()
  releaseCreation()
  const question = '为本周制定可执行的学习安排。'
  await page.getByLabel('消息', { exact: true }).fill(question)
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  await expect(page.getByLabel('消息', { exact: true })).toHaveValue(question)
  expect(accepted?.run_id).toBeTruthy()
  await expect.poll(async () => {
    const snapshot = await (await fetch(fixture + '/api/research/sessions/' + accepted!.session_id)).json()
    return snapshot.runs[0]?.status
  }, { timeout: 30_000 }).toBe('done')
  const callsBeforeRetry = (await (await fetch(fixture + '/__test/inputs')).json()).length
  await page.reload()
  await expect(page.locator('.final-answer').first()).toBeVisible()
  await page.getByLabel('消息', { exact: true }).fill(question)
  const retryResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/discussion/start')
  await page.getByRole('button', { name: '发送消息', exact: true }).click()
  const response = await retryResponse
  expect(response.status()).toBe(202)
  expect((await response.json()).run_id).toBe(accepted!.run_id)
  expect(attempts).toHaveLength(2)
  expect(attempts[1]!.request_id).toBe(attempts[0]!.request_id)
  await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible()
  const snapshot = await (await fetch(fixture + '/api/research/sessions/' + accepted!.session_id)).json()
  const session = await (await fetch(fixture + '/api/sessions/' + accepted!.session_id)).json()
  expect(snapshot.runs).toHaveLength(1)
  expect(session.messages.filter((message: { type: string }) => message.type === 'user')).toHaveLength(1)
  expect((await (await fetch(fixture + '/__test/inputs')).json()).length).toBe(callsBeforeRetry)
})
