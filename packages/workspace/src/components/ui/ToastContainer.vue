<script setup lang="ts">
import { useToast } from '@/composables/useToast'
import Icon from '@/components/ui/Icon.vue'
const { toasts, removeToast, pauseToast, resumeToast } = useToast()
function blur(event: FocusEvent, id: string) {
  if (event.currentTarget instanceof Element && event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return
  resumeToast(id, 'focus')
}
</script>
<template>
  <div class="toast-container" aria-label="操作提示">
    <TransitionGroup name="toast" tag="div" class="toast-stack">
      <div v-for="toast in toasts" :key="toast.id" class="toast-item" :class="'toast-' + toast.type" :role="toast.type === 'error' ? 'alert' : 'status'" @mouseenter="pauseToast(toast.id, 'hover')" @mouseleave="resumeToast(toast.id, 'hover')" @focusin="pauseToast(toast.id, 'focus')" @focusout="blur($event, toast.id)">
        <Icon :name="toast.type === 'error' ? 'warning' : toast.type === 'success' ? 'check' : 'info'" :size="17" />
        <span>{{ toast.message }}</span>
        <button class="icon-button" aria-label="关闭提示" @click="removeToast(toast.id)"><Icon name="x" :size="13" /></button>
      </div>
    </TransitionGroup>
  </div>
</template>
<style scoped>
.toast-container { position: fixed; bottom: 24px; right: 24px; z-index: 10000; pointer-events: none; max-width: min(380px, calc(100vw - 32px)); }
.toast-stack { display: flex; flex-direction: column; gap: 8px; }
.toast-item { display: flex; align-items: center; gap: 10px; pointer-events: auto; background: var(--gray-0); border: 1px solid var(--gray-200); border-radius: 12px; padding: 10px 12px 10px 16px; box-shadow: 0 5px 24px var(--alpha-0000000d); font-size: var(--font-size-ui); color: var(--gray-800); }
.toast-item > span { flex: 1; line-height: 1.6; overflow-wrap: anywhere; }
.toast-error > svg { color: var(--tint-b4443c); }.toast-success > svg { color: var(--tint-38734e); }
.toast-enter-active, .toast-leave-active { transition: opacity .18s, transform .18s; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translateY(8px); }
.toast-move { transition: transform .18s; }
.toast-item > svg { flex-shrink: 0; }
@media(prefers-reduced-motion:reduce) { .toast-enter-active, .toast-leave-active, .toast-move { transition: none; } }
@media(max-width:767px) { .toast-container { bottom: 18px; right: 16px; } }
</style>
