// Runs before rendering, including under Electron's strict script CSP.
try {
  const preference = localStorage.getItem('ai-group-theme') || 'light'
  document.documentElement.dataset.theme = preference === 'dark' || (preference === 'system' && matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light'
} catch { document.documentElement.dataset.theme = 'light' }
document.documentElement.style.backgroundColor = document.documentElement.dataset.theme === 'dark' ? '#191a1d' : '#ffffff'
document.documentElement.style.colorScheme = document.documentElement.dataset.theme
try {
  const size = localStorage.getItem('ai-group-text-size')
  if (size === 'compact' || size === 'large') document.documentElement.dataset.textSize = size
} catch { /* Storage is optional. The default type scale is already usable. */ }

// Provide a recovery path even if a JS chunk never arrives.
const delayedStartup = window.setTimeout(() => {
  const retry = document.querySelector('#startup .startup-retry')
  if (retry) {
    retry.hidden = false
    retry.querySelector('button').addEventListener('click', () => location.reload())
  }
}, 12000)
window.addEventListener('ai-group-ready', () => window.clearTimeout(delayedStartup), { once: true })
