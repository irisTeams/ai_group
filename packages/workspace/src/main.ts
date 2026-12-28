import { createApp, watch } from 'vue'
import App from './App.vue'
import { useToast } from '@/composables/useToast'
import { useDiscussion } from '@/composables/useDiscussion'
import { errorMessage } from '@/api/errors'

const app = createApp(App)
const { showToast } = useToast()

function reportFailure(error: unknown, fallback: string) {
  if (error instanceof DOMException && error.name === 'AbortError') return
  showToast(errorMessage(error, fallback), 'error')
}

app.config.errorHandler = error => reportFailure(error, '页面更新失败，请重试刚才的操作')

window.addEventListener('unhandledrejection', (event) => {
  // The browser's default logger can include provider bodies or request data.
  event.preventDefault()
  reportFailure(event.reason, '操作未完成，请稍后重试')
})

// Keep the same first frame while the initial session and local fonts load.
// This runs only once. Later navigation keeps the workspace visible.
watch(useDiscussion().dataReady, async () => {
  if (!document.hidden) {
    const painted = new Promise<void>(resolve => requestAnimationFrame(() => {
      void document.fonts.ready.then(() => resolve())
    }))
    await Promise.race([painted, new Promise(resolve => window.setTimeout(resolve, 150))])
  }
  document.getElementById('app')?.removeAttribute('inert')
  document.getElementById('startup')?.remove()
  window.dispatchEvent(new Event('ai-group-ready'))
}, { flush: 'post', once: true })

app.mount('#app')
