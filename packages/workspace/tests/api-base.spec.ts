import { expect, test } from '@playwright/test'
import http from 'node:http'
import path from 'node:path'
import { logPath, workspaceDir } from '../playwright.paths'
import { randomUUID } from 'node:crypto'
import type { ViteDevServer } from 'vite'

const fixture = 'http://127.0.0.1:18003'

for (const variant of ['empty', 'trailing-slashes', 'path-prefix', 'cross-origin-prefix']) {
  test(`HTTP and native SSE share the configured API base: ${variant}`, async ({ page, request }) => {
    const { createServer } = await import('vite')
    let frontendOrigin = ''
    const forwarded: string[] = []
    const gateway = http.createServer((incoming, outgoing) => {
      // This proxy targets only the disposable fixture. Its explicit CORS origin
      // is the temporary frontend, never an authenticated/user workspace.
      const origin = incoming.headers.origin
      const headers = origin === frontendOrigin ? { 'Access-Control-Allow-Origin': frontendOrigin } : {}
      if (incoming.method === 'OPTIONS') {
        outgoing.writeHead(204, { ...headers, 'Access-Control-Allow-Methods': 'GET, POST, PUT, DELETE',
          'Access-Control-Allow-Headers': 'Content-Type' })
        outgoing.end()
        return
      }
      const url = incoming.url || '/'
      forwarded.push(url)
      const upstream = http.request(fixture + url.replace(/^\/gateway(?=\/)/, ''),
        { method: incoming.method, headers: incoming.headers }, response => {
          const forwardedHeaders = Object.fromEntries(Object.entries(response.headers)
            .filter(([name]) => !name.startsWith('access-control-')))
          outgoing.writeHead(response.statusCode || 502, { ...forwardedHeaders, ...headers })
          response.pipe(outgoing)
        })
      upstream.on('error', () => outgoing.destroy())
      outgoing.on('close', () => upstream.destroy())
      incoming.pipe(upstream)
    })
    await new Promise<void>(resolve => gateway.listen(0, '127.0.0.1', resolve))
    const gatewayOrigin = `http://127.0.0.1:${(gateway.address() as { port: number }).port}`
    const base = variant === 'empty' ? '' : variant === 'path-prefix' ? '/gateway/'
      : variant === 'trailing-slashes' ? gatewayOrigin + '///' : gatewayOrigin + '/gateway/'
    let frontend: ViteDevServer | undefined
    try {
      frontend = await createServer({
        root: workspaceDir,
        configFile: path.join(workspaceDir, 'vite.config.ts'),
        cacheDir: logPath('api-base-vite-cache', variant),
        define: { 'import.meta.env.VITE_API_BASE_URL': JSON.stringify(base) },
        logLevel: 'error', clearScreen: false,
        server: { host: '127.0.0.1', port: 0, strictPort: false, proxy: {
          '/api': { target: gatewayOrigin },
          '/gateway': { target: gatewayOrigin },
        } },
      })
      await frontend.listen()
      frontendOrigin = `http://127.0.0.1:${(frontend.httpServer!.address() as { port: number }).port}`
      const created = await request.post(fixture + '/api/sessions/', { data: {
        title: 'API base ' + randomUUID(), model_ids: ['fixture-model-0', 'fixture-model-1'],
        use_memory: false, recall_history: false,
      } })
      expect(created.status()).toBe(201)
      const sessionId = (await created.json()).id as string
      const urls: URL[] = []
      const errors: string[] = []
      page.on('request', request => { if (/^\/(gateway\/)?api\//.test(new URL(request.url()).pathname)) urls.push(new URL(request.url())) })
      page.on('pageerror', error => errors.push(error.message))
      await page.goto(frontendOrigin)
      await page.locator(`[data-session-id="${sessionId}"] .session-open`).click()
      await page.getByLabel('消息', { exact: true }).fill('API 地址验证：比较两种学习安排。')
      const accepted = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/api/discussion/start'))
      await page.getByRole('button', { name: '发送消息', exact: true }).click()
      expect((await accepted).status()).toBe(202)
      await expect(page.locator('.final-answer')).toBeVisible()
      await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeVisible()
      const prefix = variant.includes('prefix') ? '/gateway' : ''
      const expectedOrigin = variant === 'empty' || variant === 'path-prefix' ? frontendOrigin : gatewayOrigin
      expect(urls.length).toBeGreaterThan(5)
      expect(urls.every(url => url.origin === expectedOrigin && url.pathname.startsWith(prefix + '/api/'))).toBe(true)
      expect(forwarded.some(url => url === prefix + '/api/discussion/start')).toBe(true)
      expect(forwarded.some(url => url.startsWith(prefix + '/api/discussion/stream/' + sessionId + '?protocol=2'))).toBe(true)
      const saved = await (await request.get(fixture + '/api/sessions/' + sessionId)).json()
      expect(saved.messages.filter((message: { type: string }) => message.type === 'ai')).toHaveLength(5)
      expect(saved.is_discussing).toBe(false)
      expect(errors).toEqual([])
    } finally {
      await page.goto('about:blank')
      await frontend?.close()
      gateway.closeAllConnections()
      await new Promise<void>(resolve => gateway.close(() => resolve()))
    }
  })
}
