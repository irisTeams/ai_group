import { onScopeDispose, readonly, ref, shallowRef } from 'vue'

interface Confirmation {
  title: string
  icon?: 'trash' | 'warning'
  description: string
  confirmLabel: string
  action: () => Promise<unknown>
}

const current = shallowRef<(Confirmation & { owner: symbol; resolve: (accepted: boolean) => void })>()
const busy = ref(false)
const error = ref('')

function finish(accepted: boolean) {
  const request = current.value
  current.value = undefined
  error.value = ''
  request?.resolve(accepted)
}

export const confirmationState = { current: readonly(current), busy: readonly(busy), error: readonly(error) }
export function cancelConfirmation() { if (!busy.value) finish(false) }
export async function submitConfirmation() {
  const request = current.value
  if (!request || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await request.action()
    if (current.value === request) finish(true)
  } catch (reason) {
    if (current.value === request) error.value = reason instanceof Error ? reason.message : '操作未完成，请重试。'
  } finally { busy.value = false }
}

export function useConfirmDialog() {
  const owner = Symbol('confirmation-owner')
  onScopeDispose(() => { if (current.value?.owner === owner) finish(false) })
  return {
    confirmAction(options: Confirmation): Promise<boolean> {
      if (current.value || busy.value) return Promise.resolve(false)
      return new Promise(resolve => { current.value = { ...options, owner, resolve } })
    },
  }
}
