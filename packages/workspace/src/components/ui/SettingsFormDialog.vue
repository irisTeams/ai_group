<script setup lang="ts">
import { onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, useId } from 'vue'
import Icon from '@/components/ui/Icon.vue'

const props = withDefaults(defineProps<{ title: string; width?: string; busy?: boolean }>(), { width: '600px' })
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const titleId = useId()

function show() {
  const element = dialog.value
  if (!element?.isConnected || element.open) return
  element.showModal()
  const field = element.querySelector<HTMLElement>('[autofocus]:enabled') ||
    element.querySelector<HTMLElement>('input:enabled:not([type=hidden]), textarea:enabled, [role=combobox]:enabled')
  field?.focus({ preventScroll: true })
}
function cancel() {
  if (!props.busy) emit('close')
}
function hide() {
  dialog.value?.close()
}
onMounted(show)
onActivated(show)
onDeactivated(hide)
onBeforeUnmount(hide)
</script>

<template>
  <dialog ref="dialog" class="settings-form-dialog" :aria-labelledby="titleId" :aria-busy="busy"
    :style="{ width }" @keydown.stop @cancel.prevent="cancel">
    <header class="settings-form-head">
      <h2 :id="titleId">{{ title }}</h2>
      <button class="icon-button" type="button" :aria-label="'关闭' + title" :disabled="busy" @click="cancel">
        <Icon name="x" :size="18" />
      </button>
    </header>
    <div class="settings-form-body"><slot /></div>
  </dialog>
</template>

<style scoped>
.settings-form-dialog {
  --dialog-gutter: clamp(16px, 4vw, 24px);
  max-width: calc(100vw - 24px);
  max-height: calc(100dvh - 32px);
  margin: auto;
  padding: 0;
  border: 1px solid var(--border-color);
  border-radius: 16px;
  color: var(--text-primary);
  background: var(--bg-surface);
  box-shadow: 0 20px 64px var(--alpha-00000024), 0 2px 8px var(--alpha-0000000a);
  overflow: hidden;
}
.settings-form-dialog[open] { display: flex; flex-direction: column; }
.settings-form-dialog::backdrop { background: var(--alpha-18181845); }
.settings-form-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex: none;
  padding: 14px var(--dialog-gutter);
  border-bottom: 1px solid var(--border-color-light);
}
.settings-form-head h2 { font-size: var(--font-size-section); font-weight: 550; overflow-wrap: anywhere; }
.settings-form-head button { flex: none; width: 34px; height: 34px; }
.settings-form-body { overflow: auto; overscroll-behavior: contain; padding: var(--dialog-gutter); scroll-padding-bottom: 88px; }
.settings-form-body :deep(form > .form-actions) {
  position: sticky;
  bottom: calc(-1 * var(--dialog-gutter));
  z-index: 1;
  margin: 8px 0 calc(-1 * var(--dialog-gutter));
  padding: 14px 0 var(--dialog-gutter);
  background: var(--bg-surface);
}
</style>
