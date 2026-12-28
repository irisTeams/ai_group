const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { externalUrl, assetPath, windowBounds } = require('../src/runtime.cjs')

test('external navigation accepts only web links without embedded credentials', () => {
  assert.equal(externalUrl('https://example.com/docs'), 'https://example.com/docs')
  for (const url of ['javascript:alert(1)', 'file:///C:/test.exe', 'ms-settings:privacy', 'https://user:password@example.com', 'app://ai-group/']) assert.equal(externalUrl(url), null)
})
test('asset paths cannot escape the packaged frontend', () => {
  const root = path.resolve('assets')
  assert.equal(assetPath(root, '/index.html'), path.join(root, 'index.html'))
  for (const value of ['/../secret.txt', '/%2e%2e/secret.txt', '/%5c..%5csecret.txt', '/%00', '/%zz']) assert.equal(assetPath(root, value), null)
})
test('window placement recovers when an old display is disconnected', () => {
  const displays = [{ workArea: { x: 0, y: 0, width: 1920, height: 1080 } }]
  assert.deepEqual(windowBounds({ width: 1400, height: 900, x: 3000, y: 120 }, displays), { width: 1400, height: 900, maximized: false })
  assert.equal(windowBounds({ width: 1, height: 1, x: 40, y: 20, maximized: true }, displays).width, 960)
})
