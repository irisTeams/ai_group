const { test } = require('node:test')
const assert = require('node:assert/strict')
const { createBrowserLauncher } = require('../src/browser.cjs')

const origin = 'http://127.0.0.1:49923'
const ticket = 'abcd0123'.repeat(8)
const service = { origin, generation: 2 }
const token = 'synthetic-private-header'

function mockLauncher(overrides = {}) {
  const requests = [], opened = []
  const launch = createBrowserLauncher({
    getService: () => service, token,
    request: async (url, options) => {
      requests.push({ url, options })
      return Response.json({ ticket, url: 'https://ignored.invalid/' })
    },
    openExternal: async url => opened.push(url),
    ...overrides,
  })
  return { requests, opened, launch }
}

test('browser launch coalesces clicks and only returns success over IPC', async () => {
  const { launch, opened, requests } = mockLauncher()
  assert.deepEqual(await Promise.all([launch('https://ignored.invalid/'), launch()]), [true, true])
  assert.equal(requests.length, 1)
  const { url, options } = requests[0]
  assert.equal(url, origin + '/_browser/launch')
  assert.equal(options.method, 'POST')
  assert.deepEqual(options.headers, { 'x-ai-group-desktop': token })
  assert.equal(options.redirect, 'error')
  assert.equal(options.credentials, 'omit')
  assert.equal(options.cache, 'no-store')
  assert.ok(options.signal instanceof AbortSignal)
  assert.deepEqual(opened, [origin + '/_browser/open/' + ticket])
})

test('offline or unexpected service addresses never receive the private header', async () => {
  for (const value of [null, 'https://example.invalid', 'http://localhost:1234', origin + '/extra',
    'http://127.0.0.1:0', 'http://127.0.0.1:65536', origin + '@example.invalid']) {
    const { launch, opened, requests } = mockLauncher({ getService: () => value && { origin: value } })
    assert.equal(await launch(), false)
    assert.deepEqual(requests, [])
    assert.deepEqual(opened, [])
  }
})

test('redirects, malformed replies and stale tickets never open a browser', async () => {
  for (const request of [
    async () => { throw new Error(token) },
    async () => new Response('not JSON'),
    async () => Response.json({ ticket }, { status: 503 }),
    async () => ({ ok: true, redirected: true, json: async () => ({ ticket }) }),
    ...[null, [ticket], ticket.slice(1), ticket + '0', ticket.toUpperCase(), ticket + '/path',
      ticket + '\n', 'https://example.invalid'].map(value => async () => Response.json({ ticket: value })),
  ]) {
    const { launch, opened } = mockLauncher({ request })
    assert.equal(await launch(), false)
    assert.deepEqual(opened, [])
  }
  for (const next of [null, { ...service, generation: 3 }, { ...service, origin: 'http://127.0.0.1:49924' }]) {
    let current = service
    const { launch, opened } = mockLauncher({ getService: () => current })
    const opening = launch()
    current = next
    assert.equal(await opening, false)
    assert.deepEqual(opened, [])
  }
})

test('shell errors stay private and a retry requests a fresh ticket', async () => {
  let attempt = 0
  const { launch, requests } = mockLauncher({
    openExternal: async url => { if (++attempt === 1) throw new Error(url) },
  })
  assert.equal(await launch(), false)
  assert.equal(await launch(), true)
  assert.equal(requests.length, 2)
})
