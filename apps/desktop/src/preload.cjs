const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('aiGroupDesktop', {
  platform: process.platform,
  setTheme: value => ipcRenderer.invoke('desktop:theme', value),
  getState: () => ipcRenderer.invoke('desktop:state'),
  getAbout: () => ipcRenderer.invoke('desktop:about'),
  getStorageUsage: () => ipcRenderer.invoke('desktop:storage-usage'),
  openAboutFolder: folder => ipcRenderer.invoke('desktop:about-folder', folder),
  minimize: () => ipcRenderer.invoke('desktop:minimize'),
  maximize: () => ipcRenderer.invoke('desktop:maximize'),
  close: () => ipcRenderer.invoke('desktop:close'),
  retry: () => ipcRenderer.invoke('desktop:retry'),
  openDataFolder: () => ipcRenderer.invoke('desktop:data-folder'),
  openInBrowser: () => ipcRenderer.invoke('desktop:open-browser'),
  onState: callback => {
    const listener = (_event, value) => callback(value)
    ipcRenderer.on('desktop:state-changed', listener)
    return () => ipcRenderer.removeListener('desktop:state-changed', listener)
  },
  onCloseRequested: callback => {
    const listener = () => callback()
    ipcRenderer.on('desktop:close-requested', listener)
    return () => ipcRenderer.removeListener('desktop:close-requested', listener)
  },
})

// Mount controls before deferred scripts so a stalled window can still be closed.
function mountStartupControls() {
  const startup = document.getElementById('startup')
  if (!startup || location.protocol !== 'app:' || location.host !== 'ai-group') return
  const controls = document.createElement('div')
  controls.className = 'startup-controls'
  controls.setAttribute('role', 'group')
  controls.setAttribute('aria-label', '窗口控制')
  function button(command, title, path) {
    const element = document.createElement('button')
    element.type = 'button'
    element.title = title
    element.setAttribute('aria-label', title + '窗口')
    element.className = 'startup-' + command
    element.innerHTML = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="' + path + '"/></svg>'
    element.addEventListener('click', () => { void ipcRenderer.invoke('desktop:' + command, true) })
    controls.append(element)
    return element
  }
  button('minimize', '最小化', 'M1 6.5h10')
  const maximize = button('maximize', '最大化', 'M1.5 1.5h9v9h-9z')
  button('close', '关闭', 'm2 2 8 8M10 2l-8 8')
  startup.prepend(controls)
  function update(_, state) {
    maximize.title = state.maximized ? '还原' : '最大化'
    maximize.setAttribute('aria-label', maximize.title + '窗口')
    maximize.querySelector('path').setAttribute('d', state.maximized ? 'M3.5 3.5V1.5h7v7h-2m-7-5h7v7h-7z' : 'M1.5 1.5h9v9h-9z')
  }
  ipcRenderer.on('desktop:state-changed', update)
  const observer = new MutationObserver(() => {
    if (startup.isConnected) return
    observer.disconnect()
    ipcRenderer.removeListener('desktop:state-changed', update)
  })
  observer.observe(startup.parentNode, { childList: true })
}
if (document.readyState === 'loading') document.addEventListener('readystatechange', mountStartupControls, { once: true })
else mountStartupControls()
