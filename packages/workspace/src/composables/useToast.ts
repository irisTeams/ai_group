import { ref } from 'vue'

export interface Toast {
  id: string
  message: string
  type: 'success' | 'error' | 'info'
}

const toasts = ref<Toast[]>([])
const timers = new Map<string, { timer?: ReturnType<typeof setTimeout>; remaining: number; started: number; pauses: Set<string> }>()

function showToast(message: string, type: 'success' | 'error' | 'info' = 'info', duration = 4000) {
  if (type === 'error') {
    const visible = toasts.value.find(item => item.type === type && item.message === message)
    if (visible) return visible.id
  }
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const toast: Toast = { id, message, type }
  // Bound the visible queue so an unseen notification never keeps running.
  while (toasts.value.length >= 3) removeToast(toasts.value[0]!.id)
  toasts.value.push(toast)
  if (duration > 0) {
    timers.set(id, { remaining: duration, started: Date.now(), pauses: new Set() })
    resumeToast(id, 'initial')
  }
  return id
}

function removeToast(id: string) {
  clearTimeout(timers.get(id)?.timer)
  timers.delete(id)
  const idx = toasts.value.findIndex(t => t.id === id)
  if (idx >= 0) {
    toasts.value.splice(idx, 1)
  }
}

function pauseToast(id: string, reason: 'hover' | 'focus') {
  const state = timers.get(id)
  if (!state) return
  if (!state.pauses.size) {
    clearTimeout(state.timer)
    state.remaining = Math.max(0, state.remaining - (Date.now() - state.started))
  }
  state.pauses.add(reason)
}

function resumeToast(id: string, reason: 'hover' | 'focus' | 'initial') {
  const state = timers.get(id)
  if (!state) return
  state.pauses.delete(reason)
  if (state.pauses.size) return
  clearTimeout(state.timer)
  state.started = Date.now()
  state.timer = setTimeout(() => removeToast(id), state.remaining)
}

export function useToast() {
  return {
    toasts,
    showToast,
    removeToast,
    pauseToast,
    resumeToast,
  }
}
