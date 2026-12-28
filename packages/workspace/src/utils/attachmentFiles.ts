export function formatBytes(bytes: number) {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  return (bytes / 1024 ** index).toLocaleString('zh-CN', { maximumFractionDigits: index ? 1 : 0 }) + ' ' + units[index]
}

export function fileExtension(name: string) {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot).toLowerCase() : ''
}

export function hasFiles(data: DataTransfer | null) {
  return !!data && (data.types.includes('Files') || Array.from(data.items).some(item => item.kind === 'file'))
}

// A clipboard may expose files through either collection. Read them synchronously
// while the browser still grants access, and keep only one copy of each entry.
export function transferFiles(data: DataTransfer) {
  const entries = Array.from(data.items).filter(item => item.kind === 'file')
  const files: File[] = []
  let folders = 0
  for (let index = 0; index < Math.max(data.files.length, entries.length); index++) {
    const entry = entries[index]
    if (entry?.webkitGetAsEntry?.()?.isDirectory) {
      folders++
      continue
    }
    const file = data.files[index] ?? entry?.getAsFile()
    if (file) files.push(file)
  }
  return { files, folders }
}
