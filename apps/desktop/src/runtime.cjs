const path = require('node:path')

function externalUrl(value) {
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch { return null }
}

// The private header is only for this process's loopback service.
async function localServiceJson(origin, endpoint, token, timeout, request = fetch, method = 'GET') {
  const port = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})$/.exec(origin)?.[1]
  if (!port || Number(port) > 65535) return null
  try {
    const response = await request(origin + endpoint, {
      method, headers: { 'x-ai-group-desktop': token }, signal: AbortSignal.timeout(timeout),
      redirect: 'error', cache: 'no-store', credentials: 'omit',
    })
    return response.ok && !response.redirected ? await response.json() : null
  } catch { return null }
}

function assetPath(root, pathname) {
  try {
    const decoded = decodeURIComponent(pathname)
    if (decoded.includes('\0') || decoded.includes('\\')) return null
    const file = path.resolve(root, '.' + decoded)
    return file.startsWith(path.resolve(root) + path.sep) ? file : null
  } catch { return null }
}

function windowBounds(saved, displays) {
  const primary = displays[0].workArea
  const width = Math.min(Math.max(Number(saved?.width) || 1320, 960), primary.width)
  const height = Math.min(Math.max(Number(saved?.height) || 880, 640), primary.height)
  const fits = Number.isFinite(saved?.x) && Number.isFinite(saved?.y) && displays.some(({ workArea: area }) =>
    saved.x + 120 < area.x + area.width && saved.x + width - 120 > area.x && saved.y >= area.y && saved.y + 80 < area.y + area.height)
  return { width, height, ...(fits ? { x: saved.x, y: saved.y } : {}), maximized: !!saved?.maximized }
}

module.exports = { externalUrl, localServiceJson, assetPath, windowBounds }
