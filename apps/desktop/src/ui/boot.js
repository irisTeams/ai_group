const desktop = window.aiGroupDesktop
const mark = document.querySelector('.startup-mark')
const recovery = document.getElementById('recovery')
const detail = document.getElementById('detail')
const retry = document.getElementById('retry')

function render(state) {
  const failed = state.status === 'error'
  const focusRetry = failed && recovery.hidden
  mark.hidden = failed
  recovery.hidden = !failed
  retry.disabled = !failed
  detail.textContent = failed ? state.error : ''
  if (focusRetry) retry.focus()
}

retry.addEventListener('click', async () => {
  if (retry.disabled) return
  render({ status: 'starting' })
  try { await desktop.retry() }
  catch { render({ status: 'error', error: '无法连接应用，请重新打开。' }) }
})

// Focus and window-size broadcasts must not replay a stale initial read.
let stateReceived = false
desktop.onState(state => { stateReceived = true; render(state) })
desktop.getState().then(state => {
  if (!stateReceived) render(state)
}).catch(() => {
  if (!stateReceived) render({ status: 'error', error: '未能连接到应用，请重新打开。' })
})
