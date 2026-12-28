// Only the test process trusts the temporary certificate. TLS hostname checks stay enabled.
const { execFileSync } = require('node:child_process')
const http = require('node:http')
const https = require('node:https')
const { once } = require('node:events')
const path = require('node:path')
const fs = require('node:fs/promises')

const paths = new Map([
  ['mcp.exa.ai', '/mcp'], ['mcp.parallel.ai', '/mcp'],
  ['api.firecrawl.dev', '/v2/search'], ['api.keenable.ai', '/v1/search/public'],
  ['api.deepseek.com', '/v1/tools/search'],
])

async function searchFixture(folder, queries, forceFallback = false) {
  const key = path.join(folder, 'fixture.key')
  const cert = path.join(folder, 'fixture.pem')
  const hostnames = [...paths.keys()].map(host => 'DNS:' + host).join(',')
  const config = path.join(folder, 'fixture.cnf')
  await fs.writeFile(config, '[req]\ndistinguished_name=dn\n[dn]\n')
  execFileSync('openssl', ['req', '-config', config, '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
    '-subj', '/CN=AI Group isolated fixture', '-addext', 'subjectAltName=' + hostnames,
    '-keyout', key, '-out', cert], { windowsHide: true, stdio: 'pipe' })
  const mistakes = []
  const provider = https.createServer({ key: await fs.readFile(key), cert: await fs.readFile(cert) }, async (req, res) => {
    try {
      const host = req.headers.host
      if (!paths.has(host) || paths.get(host) !== req.url || req.method !== 'POST') throw Error('unexpected search route')
      const deepseek = host === 'api.deepseek.com'
      if (req.headers['x-ai-group-desktop'] ||
          (deepseek ? (!forceFallback || req.headers.authorization !== 'Bearer fixture-only') : !!req.headers.authorization)) {
        throw Error('search header boundary')
      }
      const parts = []
      for await (const item of req) parts.push(item)
      const body = JSON.parse(Buffer.concat(parts))
      const arg = body.params?.arguments
      const term = body.query ?? arg?.query ?? arg?.search_queries?.[0]
      if (typeof term !== 'string' || !term.startsWith('课程材料费 公开说明 ')) throw Error('unexpected search query')
      const busy = !deepseek && (forceFallback || !queries.length)
      queries.push({ term, channel: host, busy })
      if (busy) return res.writeHead(429, { 'Retry-After': '30' }).end()
      const results = [{ title: '课程材料说明', content: '材料另付，需核实具体费用。',
        url: 'https://example.org/course/' + queries.length }]
      const response = arg ? { jsonrpc: '2.0', id: body.id, result: { structuredContent: { results } } }
        : host === 'api.firecrawl.dev' ? { data: { web: results } } : { results }
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(response))
    } catch (error) {
      mistakes.push(error.name)
      res.writeHead(400).end()
    }
  })
  const sockets = new Set()
  const mock = http.createServer((req, res) => res.writeHead(404).end())
  mock.on('connect', (req, socket, head) => {
    if (![...paths.keys()].some(host => req.url === host + ':443')) {
      mistakes.push('unknown search host')
      socket.destroy()
      return
    }
    sockets.add(socket)
    socket.once('close', () => sockets.delete(socket))
    socket.write('HTTP/1.1 200 Connection established\r\n\r\n')
    if (head.length) socket.unshift(head)
    provider.emit('connection', socket)
  })
  mock.listen(0, '127.0.0.1')
  await once(mock, 'listening')
  return {
    mistakes,
    env: {
      SSL_CERT_FILE: cert, HTTPS_PROXY: 'http://127.0.0.1:' + mock.address().port, NO_PROXY: 'localhost,127.0.0.1',
    },
    close() {
      for (const socket of sockets) socket.destroy()
      mock.close()
    },
  }
}
module.exports = { searchFixture }
