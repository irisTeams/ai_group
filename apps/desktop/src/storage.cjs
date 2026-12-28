// Use the physical ASAR file size, bypassing the virtual directory.
const fs = (process.versions.electron ? require('original-fs') : require('node:fs')).promises
const path = require('node:path')

// Sum logical file sizes without reading contents or following links.
async function directoryUsage(root, { exclude = [], maxEntries = 100000, maxMilliseconds = 8000 } = {}) {
  const key = value => process.platform === 'win32' ? value.toLowerCase() : value
  const excluded = new Set(exclude.map(value => key(path.resolve(value))))
  const deadline = Date.now() + maxMilliseconds
  let bytes = 0, entries = 0, complete = true
  const base = path.resolve(root)
  const pending = [base]
  while (pending.length) {
    if (entries >= maxEntries || Date.now() >= deadline) { complete = false; break }
    const directory = pending.pop()
    if (excluded.has(key(directory))) continue
    try {
      // Inspect each directory once, immediately before descending.
      const info = await fs.lstat(directory)
      if (!info.isDirectory() || info.isSymbolicLink()) {
        if (directory === base) return { bytes: null, status: 'unavailable' }
        complete = false
        continue
      }
      const dir = await fs.opendir(directory)
      for await (const entry of dir) {
        if (entries >= maxEntries || Date.now() >= deadline) { complete = false; break }
        entries += 1
        const filename = path.join(directory, entry.name)
        if (entry.isSymbolicLink()) continue
        if (entry.isDirectory()) { pending.push(filename); continue }
        if (excluded.has(key(filename))) continue
        try {
          const stat = await fs.lstat(filename)
          if (stat.isFile()) bytes += stat.size
        } catch { complete = false }
      }
    } catch {
      if (directory === base) return { bytes: null, status: 'unavailable' }
      complete = false
    }
  }
  return { bytes, status: complete ? 'complete' : 'partial' }
}

module.exports = { directoryUsage }
