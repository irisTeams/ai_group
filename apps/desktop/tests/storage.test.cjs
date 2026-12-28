const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { directoryUsage } = require('../src/storage.cjs')

async function fixture(t) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'ai-group-storage-'))
  t.after(() => fs.rm(root, { recursive: true, force: true }))
  return root
}

test('storage counts nested files while excluding separately counted data and directory links', async t => {
  const root = await fixture(t)
  const installation = path.join(root, 'app')
  const data = path.join(installation, 'profile')
  const outside = path.join(root, 'outside')
  await fs.mkdir(data, { recursive: true })
  await fs.mkdir(outside)
  await fs.mkdir(path.join(installation, 'resources'))
  await fs.writeFile(path.join(installation, 'app.bin'), Buffer.alloc(20))
  await fs.writeFile(path.join(installation, 'resources', 'asset.bin'), Buffer.alloc(30))
  await fs.writeFile(path.join(data, 'data.bin'), Buffer.alloc(40))
  await fs.writeFile(path.join(outside, 'external.bin'), Buffer.alloc(100))
  await fs.symlink(outside, path.join(installation, 'link'), process.platform === 'win32' ? 'junction' : 'dir')
  assert.deepEqual(await directoryUsage(installation, { exclude: [data] }), { bytes: 50, status: 'complete' })
  if (process.platform === 'win32') {
    assert.deepEqual(await directoryUsage(installation, { exclude: [data.toUpperCase()] }), { bytes: 50, status: 'complete' })
  }
  assert.deepEqual(await directoryUsage(data), { bytes: 40, status: 'complete' })
  assert.deepEqual(await directoryUsage(path.join(installation, 'link')), { bytes: null, status: 'unavailable' })
})

test('storage distinguishes an empty directory from an inaccessible or missing root', async t => {
  const root = await fixture(t)
  assert.deepEqual(await directoryUsage(root), { bytes: 0, status: 'complete' })
  assert.deepEqual(await directoryUsage(path.join(root, 'missing')), { bytes: null, status: 'unavailable' })
  const file = path.join(root, 'not-a-directory')
  await fs.writeFile(file, 'hello')
  assert.deepEqual(await directoryUsage(file), { bytes: null, status: 'unavailable' })
})

test('bounded scans report partial sizes instead of presenting an incomplete total as exact', async t => {
  const root = await fixture(t)
  for (const name of ['one', 'two', 'three']) await fs.writeFile(path.join(root, name), Buffer.alloc(10))
  assert.deepEqual(await directoryUsage(root, { maxEntries: 1 }), { bytes: 10, status: 'partial' })
  assert.deepEqual(await directoryUsage(root, { maxMilliseconds: 0 }), { bytes: 0, status: 'partial' })
})
