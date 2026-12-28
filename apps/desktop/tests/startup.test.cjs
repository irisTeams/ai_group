const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { EventEmitter } = require('node:events')
const { PassThrough } = require('node:stream')
const { startupMessage, serviceExitMessage, launchMessage, checkInstallation, waitForPort, serviceReady, serviceActive } = require('../src/startup.cjs')

function service() {
  return Object.assign(new EventEmitter(), { stdout: new PassThrough() })
}
function released(child) {
  assert.equal(child.listenerCount('error'), 0)
  assert.equal(child.listenerCount('exit'), 0)
  assert.equal(child.stdout.listenerCount('data'), 0)
}

test('startup accepts one complete ready line across buffers and stops parsing stdout', async () => {
  const child = service()
  const pending = waitForPort(child)
  child.stdout.write('ignored AI_GROUP_READY {"port":12}\r\nAI_GROU')
  child.stdout.write('P_READY {"port":49')
  child.stdout.write('921}\r\nAI_GROUP_READY {"port":0}\n')
  assert.equal(await pending, 49921)
  released(child)
  child.stdout.end('application log')
})

test('a legacy database rebuild extends the launch deadline until the service is ready', async () => {
  const child = service()
  const pending = waitForPort(child, 5)
  child.stdout.write('AI_GROUP_UPGRADING\r\n')
  await new Promise(resolve => setTimeout(resolve, 12))
  child.stdout.write('AI_GROUP_READY {"port":8765}\n')
  assert.equal(await pending, 8765)
  released(child)
})

test('exit, rejected launch, invalid metadata and timeout release startup listeners', async () => {
  for (const [signal, reason] of [
    [child => child.emit('exit', 23), /更新应用/],
    [child => child.emit('error', Object.assign(new Error('PRIVATE'), { code: 'ENOENT' })), /重新安装/],
    [child => child.stdout.write('AI_GROUP_READY {PRIVATE}\n'), /信息无效/],
    [child => child.stdout.write('AI_GROUP_READY {"port":65536}\n'), /信息无效/],
    [child => child.stdout.write('AI_GROUP_READY {"port":"10"}\n'), /信息无效/],
    [child => child.stdout.write('AI_GROUP_READY {"port":'), /超时/],
  ]) {
    const child = service()
    const pending = waitForPort(child, 50)
    signal(child)
    await assert.rejects(pending, error => reason.test(startupMessage(error)) && !error.message.includes('PRIVATE'))
    released(child)
    child.stdout.end()
  }
})

test('recovery and close probes only use the local service, with bounded requests and no redirects', async () => {
  const origin = 'http://127.0.0.1:9564'
  const calls = []
  const request = async (url, options) => {
    calls.push({ url, options })
    return Response.json(url.endsWith('/health') ? { status: 'ok', database: 'ready' } : { active: false })
  }
  assert.equal(await serviceReady(origin, 'test', request), true)
  assert.equal(await serviceActive(origin, 'test', request), false)
  assert.equal(await serviceActive(origin, 'test', async () => Response.json({ active: true })), true)
  for (const invalid of ['http://127.0.0.1:0', 'http://127.0.0.1:9898/path', 'http://example.invalid']) {
    assert.equal(await serviceReady(invalid, 'test', request), false)
    assert.equal(await serviceActive(invalid, 'test', request), null)
  }
  assert.deepEqual(calls.map(item => item.url), [origin + '/health', origin + '/api/sessions/activity'])
  for (const { options } of calls) {
    assert.equal(options.redirect, 'error')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.headers['x-ai-group-desktop'], 'test')
    assert.ok(options.signal instanceof AbortSignal)
  }
})

test('unreadable or unavailable services never report idle or healthy', async () => {
  const origin = 'http://127.0.0.1:9564'
  for (const request of [
    async () => { throw new Error('private') },
    async () => new Response('invalid'),
    async () => Response.json({ active: 'false', status: 'ok' }),
    async () => Response.json({ active: false, status: 'ok', database: 'ready' }, { status: 503 }),
    async () => ({ ok: true, redirected: true, json: async () => ({ active: false, status: 'ok', database: 'ready' }) }),
  ]) {
    assert.equal(await serviceReady(origin, 'test', request), false)
    assert.equal(await serviceActive(origin, 'test', request), null)
  }
})

test('startup distinguishes profile errors from blocked or missing program files without leaking paths', () => {
  const failure = code => Object.assign(new Error('PRIVATE_PATH: hidden credentials'), { code })
  assert.match(startupMessage(failure('EPERM')), /本地数据/)
  assert.match(startupMessage(failure('EEXIST')), /同名/)
  assert.match(startupMessage(failure('ENOSPC')), /磁盘空间/)
  assert.match(startupMessage(failure('ENAMETOOLONG')), /路径太长/)
  assert.match(launchMessage(failure('EPERM')), /安装目录/)
  assert.match(launchMessage(failure('ENOENT')), /重新安装/)
  for (const code of ['EACCES', 'ENOENT', 'UNKNOWN']) {
    assert.doesNotMatch(startupMessage(failure(code)), /PRIVATE_PATH|credentials/)
    assert.doesNotMatch(launchMessage(failure(code)), /PRIVATE_PATH|credentials/)
  }
})

test('service startup statuses describe the right recovery for each kind of failure', () => {
  for (const [code, text] of [
    [20, /权限/], [21, /磁盘空间/], [22, /占用/], [23, /更新应用/], [24, /备份/],
    [25, /重新安装/], [26, /路径太长/], [27, /Windows 账户/], [null, /重试/], [1, /重试/],
  ]) assert.match(serviceExitMessage(code), text)
})

test('startup checks Vite entries, preloads, stylesheet and service at Unicode paths before navigation', async t => {
  const temp = await fs.realpath(os.tmpdir())
  const root = await fs.mkdtemp(path.join(temp, 'ai-group-启动 #100% &-'))
  t.after(async () => {
    assert.equal(path.dirname(await fs.realpath(root)), temp)
    await fs.rm(root, { recursive: true, force: true })
  })
  const service = path.join(root, 'test-api.exe')
  const verify = () => checkInstallation(root, service)
  const incomplete = async () => assert.rejects(verify, error =>
    !error.message.includes(root) && /重新安装/.test(startupMessage(error)))
  await incomplete()
  const index = path.join(root, 'index.html')
  await fs.writeFile(index, '<html><body>Unexpected content</body></html>')
  await incomplete()
  await fs.writeFile(index, '<script src="/assets/main-0123.js" type="module"></script>' +
    '<link rel="modulepreload" href="/assets/dependency.js">' +
    '<link rel="stylesheet" href="/style.css?v=1">')
  await fs.mkdir(path.join(root, 'assets'))
  const required = [service, path.join(root, 'assets/main-0123.js'), path.join(root, 'assets/dependency.js'), path.join(root, 'style.css')]
  for (const file of required) await fs.writeFile(file, 'asset')
  await verify()
  for (const file of required) {
    await fs.unlink(file)
    await incomplete()
    await fs.writeFile(file, '')
    await incomplete()
    await fs.writeFile(file, 'restored')
    await verify()
  }
})
