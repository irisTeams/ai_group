<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { cancelConfirmation, confirmationState, submitConfirmation } from '@/composables/useConfirmDialog'
import Icon from '@/components/ui/Icon.vue'
import StatusRing from '@/components/ui/StatusRing.vue'

const { current, busy, error } = confirmationState
const dialog = ref<HTMLDialogElement>()
const cancelButton = ref<HTMLButtonElement>()
const id = useId()
function trapFocus(event: KeyboardEvent) {
  const buttons = dialog.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')
  if (!buttons?.length) { event.preventDefault(); dialog.value?.focus(); return }
  const first = buttons[0]!
  const last = buttons[buttons.length - 1]!
  if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}
watch(current, async request => {
  if (!request) { dialog.value?.close(); return }
  await nextTick()
  if (current.value !== request) return
  dialog.value?.showModal()
  cancelButton.value?.focus()
})
onBeforeUnmount(cancelConfirmation)
</script>

<template>
  <dialog ref="dialog" class="confirm-dialog" tabindex="-1" :aria-labelledby="`${id}-title`" :aria-describedby="`${id}-description`" :aria-busy="busy" @cancel.prevent="cancelConfirmation" @keydown.stop @keydown.tab="trapFocus">
    <template v-if="current">
      <div class="confirm-symbol" aria-hidden="true"><Icon :name="current.icon || 'trash'" :size="21" /></div>
      <h2 :id="`${id}-title`">{{ current.title }}</h2>
      <p :id="`${id}-description`" class="confirm-description">{{ current.description }}</p>
      <p v-if="error" class="confirm-error" role="alert"><Icon name="warning" :size="15" />{{ error }}</p>
      <footer>
        <button ref="cancelButton" type="button" class="cancel-btn" :disabled="busy" @click="cancelConfirmation">取消</button>
        <button type="button" class="confirm-submit" :disabled="busy" @click="submitConfirmation"><StatusRing v-if="busy" status="running" /><span>{{ busy ? '处理中…' : current.confirmLabel }}</span></button>
      </footer>
    </template>
  </dialog>
</template>

<style scoped>
.confirm-dialog { margin: auto; width: min(440px, calc(100vw - 32px)); max-height: calc(100dvh - 48px); overflow-y: auto; padding: 26px; border: 1px solid var(--border-color); border-radius: 16px; background: var(--bg-surface); color: var(--text-primary); box-shadow: 0 24px 80px var(--alpha-00000024), 0 2px 8px var(--alpha-0000000a); }
.confirm-dialog[open] { animation: confirm-in 160ms ease-out; }
.confirm-dialog::backdrop { background: var(--alpha-18181845); animation: backdrop-in 160ms ease-out; }
.confirm-symbol { display: grid; place-items: center; width: 42px; height: 42px; margin-bottom: 19px; border: 1px solid var(--border-color); border-radius: 12px; background: var(--bg-surface-hover); color: var(--text-secondary); }
h2 { font-size: var(--font-size-section); font-weight: 580; letter-spacing: -.3px; line-height: 1.5; }
.confirm-description { margin-top: 9px; color: var(--text-secondary); font-size: var(--font-size-ui); line-height: 1.85; overflow-wrap: anywhere; }
.confirm-error { display: flex; align-items: flex-start; gap: 7px; margin-top: 16px; padding: 10px 12px; border-radius: 8px; background: var(--color-danger-bg); color: var(--color-danger); font-size: var(--font-size-ui); line-height: 1.7; overflow-wrap: anywhere; }
.confirm-error svg { flex-shrink: 0; margin-top: 3px; }
footer { display: flex; justify-content: flex-end; gap: 9px; margin-top: 25px; }
footer button { min-height: 38px; padding: 9px 16px; border-radius: 8px; font-size: var(--font-size-ui); }
.confirm-submit { display: flex; align-items: center; gap: 7px; color: var(--gray-0); background: var(--color-danger); border: 1px solid transparent; transition: background 140ms; }
.confirm-submit:hover:not(:disabled) { background: var(--color-danger-hover); }
@keyframes confirm-in { from { opacity: 0; transform: translateY(6px) scale(.985); } }
@keyframes backdrop-in { from { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .confirm-dialog[open], .confirm-dialog::backdrop { animation: none; } }
@media (max-width: 480px) { .confirm-dialog { padding: 22px; } footer button { min-height: 44px; } }
</style>
