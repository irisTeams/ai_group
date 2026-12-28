const fs = require('node:fs/promises')
const path = require('node:path')
const { assetPath, localServiceJson } = require('./runtime.cjs')

class StartupError extends Error {}

const permissions = '无法写入本地数据，请检查数据文件夹的权限。'
const diskFull = '磁盘空间不足，请腾出空间后重新连接。'
const incomplete = '应用文件缺失或损坏，请重新安装 AI Group。'
const blocked = '系统阻止了应用运行，请检查安装目录的访问权限。'
const longPath = '文件路径太长，请使用更短的文件夹路径。'
// Match packages/engine/app/core/startup.py without exposing child process output.
const serviceErrors = new Map([
  [20, permissions],
  [21, diskFull],
  [22, '本地数据正被占用，请关闭其他 AI Group 窗口后重试。'],
  [23, '这份数据由新版 AI Group 保存，请更新应用后再打开。'],
  [24, '本地数据库无法读取，请先备份数据文件夹。'],
  [25, incomplete],
  [26, longPath],
  [27, '无法使用工作区密钥，请用原电脑上的 Windows 账户打开，或恢复不含密钥的副本。'],
])

function startupMessage(cause) {
  if (cause instanceof StartupError) return cause.message
  if (['EACCES', 'EPERM', 'EROFS'].includes(cause?.code)) return permissions
  if (['ENOTDIR', 'EISDIR', 'EEXIST'].includes(cause?.code)) return '数据目录与已有文件同名，请检查数据文件夹。'
  if (cause?.code === 'ENAMETOOLONG') return longPath
  if (['ENOSPC', 'EDQUOT'].includes(cause?.code)) return diskFull
  if (cause?.name === 'TimeoutError') return '连接超时，请重新连接。'
  return '暂时无法连接本地服务，请重试。'
}

function serviceExitMessage(code) {
  return serviceErrors.get(code) || '本地服务启动失败，请重试。'
}

function launchMessage(cause) {
  if (['EACCES', 'EPERM'].includes(cause?.code)) return blocked
  if (cause?.code === 'ENAMETOOLONG') return longPath
  if (['ENOENT', 'ENOTDIR', 'ENOEXEC'].includes(cause?.code)) return incomplete
  return startupMessage(cause)
}

// A missing app:// asset can resolve as a successful 404 navigation.
// Read the generated asset names from the current index.
async function checkInstallation(frontend, executable) {
  try {
    const html = await fs.readFile(path.join(frontend, 'index.html'), 'utf8')
    const files = [executable]
    let entry = false
    for (const [tag] of html.matchAll(/<(?:script|link)\b[^>]*>/gi)) {
      const url = /\b(?:src|href)=["'](\/[^"'?#]+\.(?:js|css))(?:[?#][^"']*)?["']/i.exec(tag)?.[1]
      if (!url) continue
      if (/^<script\b/i.test(tag) && /\btype=["']module["']/i.test(tag)) entry = true
      const file = assetPath(frontend, url)
      if (!file) throw new StartupError(incomplete)
      files.push(file)
    }
    if (!entry) throw new StartupError(incomplete)
    await Promise.all(files.map(async file => {
      const stat = await fs.stat(file)
      if (!stat.isFile() || !stat.size) throw new StartupError(incomplete)
    }))
  } catch (cause) {
    throw new StartupError(launchMessage(cause))
  }
}

function waitForPort(child, timeout = 60000) {
  return new Promise((resolve, reject) => {
    let pending = ''
    const timedOut = () => fail('本地服务启动超时，请重试。')
    let timer = setTimeout(timedOut, timeout)
    let upgrading = false
    function release() {
      clearTimeout(timer)
      child.off('error', onError)
      child.off('exit', onExit)
      child.stdout.off('data', onData)
      // Drain the pipe without retaining any later service output.
      child.stdout.resume()
    }
    function fail(message) {
      release()
      reject(new StartupError(message))
    }
    function onError(cause) { fail(launchMessage(cause)) }
    function onExit(code) { fail(serviceExitMessage(code)) }
    function onData(chunk) {
      const lines = (pending + chunk.toString()).split('\n')
      pending = lines.pop().slice(-16384)
      for (const line of lines) {
        if (!upgrading && line.trim() === 'AI_GROUP_UPGRADING') {
          // Rebuilding a large legacy workspace can outlast the normal launch timeout.
          upgrading = true
          clearTimeout(timer)
          timer = setTimeout(timedOut, 15 * 60 * 1000)
          continue
        }
        if (!line.startsWith('AI_GROUP_READY ')) continue
        const invalid = '本地服务启动信息无效，请重新连接。'
        let port
        try { port = JSON.parse(line.slice('AI_GROUP_READY '.length))?.port }
        catch { return fail(invalid) }
        if (!Number.isInteger(port) || port < 1 || port > 65535) return fail(invalid)
        release()
        return resolve(port)
      }
    }
    child.once('error', onError)
    child.once('exit', onExit)
    child.stdout.on('data', onData)
  })
}

async function serviceReady(origin, token, request = fetch) {
  const info = await localServiceJson(origin, '/health', token, 4000, request)
  return info?.status === 'ok' && info.database === 'ready'
}

async function serviceActive(origin, token, request = fetch) {
  const info = await localServiceJson(origin, '/api/sessions/activity', token, 1000, request)
  return typeof info?.active === 'boolean' ? info.active : null
}

module.exports = {
  StartupError, startupMessage, serviceExitMessage, launchMessage, checkInstallation, waitForPort, serviceReady, serviceActive,
}
