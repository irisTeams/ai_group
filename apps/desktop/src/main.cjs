const { app, BrowserWindow, dialog, ipcMain, Menu, protocol, net, session, shell, screen, nativeTheme } = require('electron')
const { mkdirSync } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { spawn } = require('node:child_process')
const { externalUrl, assetPath, windowBounds } = require('./runtime.cjs')
const { StartupError, startupMessage, checkInstallation, waitForPort, serviceReady, serviceActive } = require('./startup.cjs')
const { directoryUsage } = require('./storage.cjs')
const { createBrowserLauncher } = require('./browser.cjs')

protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true, corsEnabled: true } }])
app.setName('AI Group')
app.setAppUserModelId('com.aigroup.desktop')
function startupFailure(cause) {
  dialog.showErrorBox('无法打开 AI Group', startupMessage(cause))
  app.exit(1)
}
// The single-instance lock requires a profile before the window exists.
try {
  const custom = process.env.AI_GROUP_DESKTOP_PROFILE
  const profile = custom ? path.resolve(custom) : app.getPath('userData')
  mkdirSync(profile, { recursive: true })
  if (custom) app.setPath('userData', profile)
  if (!app.requestSingleInstanceLock()) return app.quit()
} catch (cause) { return startupFailure(cause) }
const repositoryRoot = path.resolve(__dirname, '../../..')
const frontend = app.isPackaged ? path.join(process.resourcesPath, 'frontend') : path.join(repositoryRoot, 'packages', 'workspace', 'dist')
const dataFolder = path.join(app.getPath('userData'), 'workspace')
const installationPath = app.isPackaged ? path.dirname(app.getPath('exe')) : app.getAppPath()
const stateFile = path.join(app.getPath('userData'), 'window.json')
const appearanceFile = path.join(app.getPath('userData'), 'appearance.json')
const bootUrl = 'app://ai-group/_desktop/boot.html'
const themes = ['light', 'dark', 'system']
const background = () => nativeTheme.shouldUseDarkColors ? '#191a1d' : '#ffffff'
const token = crypto.randomBytes(32).toString('hex')
let win, backend, origin, stopping = false, loading = false, forceClose = false, loaded = false
let error = '', windowSaveTimer, serverGeneration = 0
let windowSave = Promise.resolve()
let storageRequest
let openingBoot
const mimeTypes = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.json': 'application/json' }

function state() {
  return { version: app.getVersion(), maximized: win?.isMaximized() || false, focused: win?.isFocused() || false,
    status: error ? 'error' : loaded ? 'ready' : 'starting', error }
}
function broadcast() { if (win && !win.isDestroyed()) win.webContents.send('desktop:state-changed', state()) }
function about() {
  return { version: app.getVersion(), packaged: app.isPackaged, platform: process.platform, arch: process.arch,
    electron: process.versions.electron, chromium: process.versions.chrome,
    installationPath, dataPath: app.getPath('userData') }
}
function storageUsage() {
  // Share one scan across concurrent requests.
  if (!storageRequest) storageRequest = Promise.all([
    app.isPackaged ? directoryUsage(installationPath, { exclude: [app.getPath('userData')] }) : null,
    directoryUsage(app.getPath('userData')),
  ]).then(([installation, data]) => ({ installation, data })).finally(() => { storageRequest = undefined })
  return storageRequest
}
function trusted(event) { return event.sender === win?.webContents && event.senderFrame === win.webContents.mainFrame && event.senderFrame.url.startsWith('app://ai-group/') }
function handle(name, callback) {
  ipcMain.handle('desktop:' + name, (event, value) => {
    if (!trusted(event)) throw new Error('Untrusted desktop request')
    return callback(value)
  })
}

async function readPreference(file) {
  try { return JSON.parse(await fs.readFile(file, 'utf8')) }
  catch (cause) {
    if (cause.code !== 'ENOENT') console.warn('无法读取窗口设置，已使用默认值。')
    return null
  }
}
function saveWindow() {
  clearTimeout(windowSaveTimer)
  if (!win || win.isDestroyed()) return windowSave
  const value = JSON.stringify({ ...win.getNormalBounds(), maximized: win.isMaximized() })
  // Wait for scheduled writes before persisting the final window size on exit.
  windowSave = windowSave.then(() => fs.writeFile(stateFile, value))
    .catch(() => console.warn('窗口位置未保存。'))
  return windowSave
}
async function stopBackend() {
  const child = backend
  backend = undefined
  origin = undefined
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return
  await new Promise(resolve => {
    const timeout = setTimeout(() => { child.kill(); resolve() }, 9000)
    child.once('exit', () => { clearTimeout(timeout); resolve() })
    child.stdin.end()
  })
}
async function bootPage(reload = false) {
  loaded = false
  if (stopping || !win || win.isDestroyed()) return
  if (openingBoot) return openingBoot
  // Keep the recovery screen mounted while retrying.
  if (!reload && win.webContents.getURL() === bootUrl) { broadcast(); return }
  openingBoot = win.loadURL(bootUrl).finally(() => { openingBoot = undefined })
  return openingBoot
}

async function recoverWorkspace(message, reload = false) {
  error = message
  try { await bootPage(reload) }
  catch {
    if (stopping || win.isDestroyed()) return
    // A missing or broken recovery page cannot display its own error.
    dialog.showErrorBox('工作区加载失败', '无法显示恢复页面，请重新打开 AI Group。')
    if (!origin) app.quit()
  }
}

async function openWorkspace(child) {
  await win.loadURL('app://ai-group/')
  if (stopping || backend !== child || !origin || error) return
  loaded = true
  broadcast()
}

async function retryWorkspace() {
  if (loading || stopping || loaded) return
  const child = backend
  const address = origin
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null || !address) return startBackend()
  // A slow probe after a renderer crash must not interrupt active browser sessions.
  const current = () => !stopping && !win.isDestroyed() && backend === child && origin === address
  loading = true
  error = ''
  broadcast()
  try {
    const ready = await serviceReady(address, token)
    if (!current()) return
    if (!ready) throw new StartupError('本地服务暂时没有响应，请稍后重试。')
    await openWorkspace(child)
  } catch (cause) {
    if (!current()) return
    await recoverWorkspace(error || startupMessage(cause))
  } finally { loading = false }
}

async function startBackend() {
  if (loading || stopping) return
  loading = true
  error = ''
  const generation = ++serverGeneration
  try {
    await bootPage()
    await stopBackend()
    if (stopping || win.isDestroyed()) return
    await fs.mkdir(dataFolder, { recursive: true })
    const executable = app.isPackaged ? path.join(process.resourcesPath, 'backend', 'ai-group-api.exe')
      : path.join(repositoryRoot, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
    const args = app.isPackaged ? [] : [path.join(__dirname, '..', 'service.py')]
    if (app.isPackaged) await checkInstallation(frontend, executable)
    if (stopping || win.isDestroyed()) return
    backend = spawn(executable, args, { cwd: dataFolder, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
      env: { ...process.env, AI_GROUP_DESKTOP_DATA: dataFolder, AI_GROUP_DESKTOP_TOKEN: token, DEBUG: 'false', PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' } })
    const child = backend
    child.stdin.on('error', cause => {
      if (!stopping && cause.code !== 'EPIPE') console.warn('本地服务的控制连接已中断。')
    })
    const port = await waitForPort(child)
    if (stopping || backend !== child) return
    const address = `http://127.0.0.1:${port}`
    if (!await serviceReady(address, token) || child.exitCode !== null || child.signalCode !== null) {
      throw new StartupError('本地数据暂时无法打开，请重试。')
    }
    if (stopping || generation !== serverGeneration) return
    origin = address
    child.once('exit', () => {
      if (!stopping && backend === child && generation === serverGeneration) {
        origin = undefined
        void recoverWorkspace('本地服务已停止，已保存的数据仍在。')
      }
    })
    await openWorkspace(child)
  } catch (cause) {
    await stopBackend()
    if (stopping || generation !== serverGeneration) return
    await recoverWorkspace(error || startupMessage(cause))
  } finally { loading = false }
}

async function configureProtocol() {
  protocol.handle('app', async request => {
    const url = new URL(request.url)
    if (url.host !== 'ai-group') return new Response('Not found', { status: 404 })
    if (url.pathname.startsWith('/api/')) {
      if (!origin) return Response.json({ detail: '本地服务正在连接，请稍后重试。' }, { status: 503 })
      const headers = new Headers(request.headers)
      headers.set('x-ai-group-desktop', token)
      headers.delete('host')
      headers.delete('origin')
      try {
        return await net.fetch(origin + url.pathname + url.search, { method: request.method, headers,
          body: ['GET', 'HEAD'].includes(request.method) ? undefined : await request.arrayBuffer(), signal: request.signal })
      } catch { return Response.json({ detail: '本地连接中断，请重试。' }, { status: 503 }) }
    }
    const desktopPage = url.pathname.startsWith('/_desktop/')
    const root = desktopPage ? path.join(__dirname, 'ui') : frontend
    const pathname = desktopPage ? url.pathname.slice('/_desktop'.length) : url.pathname === '/' ? '/index.html' : url.pathname
    const file = assetPath(root, pathname)
    if (!file) return new Response('Forbidden', { status: 403 })
    try {
      const bytes = await fs.readFile(file)
      return new Response(bytes, { headers: {
        'Content-Type': mimeTypes[path.extname(file)] || 'application/octet-stream',
        'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-src 'none'",
        'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache',
      } })
    } catch { return new Response('Not found', { status: 404 }) }
  })
}

function closeWindow() {
  if (stopping || win.isDestroyed()) return
  forceClose = true
  win.close()
}

// Window close and app.quit() must pass through the same activity check exactly once.
function requestClose(event) {
  if (forceClose || stopping || !origin || win.isDestroyed()) return false
  event.preventDefault()
  if (loaded) win.webContents.send('desktop:close-requested')
  else void closeBootWindow()
  return true
}

// During renderer recovery, only the native dialog can confirm a shared exit.
let checkingBootExit = false
async function closeBootWindow() {
  if (checkingBootExit || stopping || win.isDestroyed()) return
  if (!origin || !backend) return closeWindow()
  checkingBootExit = true
  try {
    const active = await serviceActive(origin, token)
    if (stopping || win.isDestroyed()) return
    if (active !== false) {
      const choice = await dialog.showMessageBox(win, {
        type: 'question', buttons: ['取消', '退出应用'], defaultId: 0, cancelId: 0, noLink: true,
        message: active ? '结束讨论并退出？' : '退出应用？',
        detail: active ? '退出会中断正在生成的讨论。' : '无法确认其他会话的状态，退出可能中断生成。',
      })
      if (choice.response !== 1) return
    }
    closeWindow()
  } finally { checkingBootExit = false }
}

function openLink(value) {
  const url = externalUrl(value)
  if (url) void shell.openExternal(url).catch(() => dialog.showErrorBox('链接打开失败', '请检查默认浏览器设置。'))
}

async function createWindow() {
  const saved = await readPreference(stateFile)
  const { maximized, ...bounds } = windowBounds(saved, screen.getAllDisplays())
  win = new BrowserWindow({ ...bounds, minWidth: 960, minHeight: 640, frame: false, show: false,
    title: 'AI Group', backgroundColor: background(), icon: path.join(frontend, 'favicon.ico'),
    accentColor: false,
    autoHideMenuBar: true, webPreferences: { preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true, spellcheck: false } })
  win.webContents.setWindowOpenHandler(({ url }) => { openLink(url); return { action: 'deny' } })
  win.webContents.on('will-navigate', (event, url) => { event.preventDefault(); openLink(url) })
  win.webContents.on('will-attach-webview', event => event.preventDefault())
  win.webContents.on('render-process-gone', () => {
    if (stopping) return
    void recoverWorkspace('工作区连接中断，请重新连接。', true)
  })
  win.webContents.on('did-finish-load', broadcast)
  win.once('ready-to-show', () => { if (maximized) win.maximize(); win.show() })
  for (const name of ['maximize', 'unmaximize', 'focus', 'blur']) win.on(name, broadcast)
  for (const name of ['resize', 'move']) win.on(name, () => { clearTimeout(windowSaveTimer); windowSaveTimer = setTimeout(saveWindow, 250) })
  win.on('close', event => {
    if (!requestClose(event)) void saveWindow()
  })
  await startBackend()
}

app.whenReady().then(async () => {
  Menu.setApplicationMenu(null)
  session.defaultSession.setPermissionRequestHandler((_contents, permission, callback) => callback(permission === 'clipboard-sanitized-write'))
  session.defaultSession.setPermissionCheckHandler((_contents, permission) => permission === 'clipboard-sanitized-write')
  await configureProtocol()
  handle('state', state)
  handle('about', about)
  handle('storage-usage', storageUsage)
  handle('about-folder', folder => {
    if (folder !== 'installation' && folder !== 'data') throw new Error('Invalid folder')
    return shell.openPath(folder === 'installation' ? installationPath : app.getPath('userData'))
  })
  handle('minimize', () => win.minimize())
  handle('maximize', () => { win.isMaximized() ? win.unmaximize() : win.maximize(); return state() })
  handle('close', fromBoot => fromBoot || !loaded ? closeBootWindow() : closeWindow())
  handle('retry', () => { void retryWorkspace() })
  handle('data-folder', () => shell.openPath(dataFolder))
  handle('open-browser', createBrowserLauncher({
    getService: () => loaded && !stopping && !forceClose && origin ? { origin, generation: serverGeneration } : null,
    token, openExternal: url => shell.openExternal(url),
  }))
  const appearance = await readPreference(appearanceFile)
  nativeTheme.themeSource = themes.includes(appearance?.theme) ? appearance.theme : 'light'
  nativeTheme.on('updated', () => { if (win && !win.isDestroyed()) win.setBackgroundColor(background()) })
  handle('theme', async value => {
    if (!themes.includes(value)) throw new Error('Invalid theme')
    nativeTheme.themeSource = value
    if (win && !win.isDestroyed()) win.setBackgroundColor(background())
    await fs.writeFile(appearanceFile, JSON.stringify({ theme: value }))
  })
  await createWindow()
}).catch(startupFailure)
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.show(); win.focus() } })
app.on('window-all-closed', () => app.quit())
app.on('before-quit', event => {
  if (stopping || requestClose(event)) return
  event.preventDefault()
  stopping = true
  void saveWindow().then(stopBackend).finally(() => app.exit())
})
