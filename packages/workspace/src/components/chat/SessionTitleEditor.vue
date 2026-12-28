<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, useId } from 'vue'
import { useSessions } from '@/composables/useSessions'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ sessionId: string; title: string; compact?: boolean }>()
const emit = defineEmits<{ close: [sessionId: string, restoreFocus?: boolean] }>()
const { updateSessionTitle } = useSessions()
const draft = ref(props.title)
const input = ref<HTMLInputElement>()
const editor = ref<HTMLFormElement>()
const busy = ref(false)
const composing = ref(false)
const error = ref('')
const errorId = useId()
function outside(event: PointerEvent) {
  if (!busy.value && editor.value && !event.composedPath().includes(editor.value)) emit('close', props.sessionId, false)
}
onMounted(async () => {
  document.addEventListener('pointerdown', outside, true)
  await nextTick()
  input.value?.focus()
  input.value?.select()
})
onUnmounted(() => document.removeEventListener('pointerdown', outside, true))

async function save() {
  if (busy.value || composing.value) return
  const title = draft.value.trim()
  if (!title) { error.value = '请输入会话名称'; input.value?.focus(); return }
  if (title === props.title) { emit('close', props.sessionId); return }
  busy.value = true
  error.value = ''
  try { await updateSessionTitle(props.sessionId, title); emit('close', props.sessionId) }
  catch { error.value = '保存失败，请重试'; await nextTick(); input.value?.focus() }
  finally { busy.value = false }
}
function keydown(event: KeyboardEvent) {
  if (event.isComposing || composing.value || event.keyCode === 229) { if (event.key === 'Enter') event.preventDefault(); return }
  if (event.key === 'Enter' && event.target === input.value) { event.preventDefault(); void save() }
  if (event.key === 'Escape' && !busy.value) { event.preventDefault(); event.stopPropagation(); emit('close', props.sessionId) }
}
</script>
<template>
  <form ref="editor" class="session-title-editor" :class="{ compact, invalid: error }" aria-label="编辑会话标题" novalidate @submit.prevent="save" @keydown="keydown">
    <div class="title-editor-field">
      <input ref="input" v-model="draft" aria-label="会话名称" autocomplete="off" spellcheck="false" maxlength="200" :readonly="busy" :aria-invalid="!!error" :aria-describedby="error ? errorId : undefined" @input="error = ''" @compositionstart="composing = true" @compositionend="composing = false" />
      <div class="title-editor-actions">
        <button type="button" class="icon-button" aria-label="取消修改标题" :disabled="busy" @click="emit('close', sessionId)"><Icon name="x" :size="14" /></button>
        <button type="submit" class="icon-button title-save" aria-label="保存会话标题" :disabled="busy"><span v-if="busy" class="loading-ring" /><Icon v-else name="check" :size="15" /></button>
      </div>
    </div>
    <p v-if="error" :id="errorId" class="title-editor-error" role="alert">{{ error }}</p>
  </form>
</template>
<style scoped>
.session-title-editor { min-width: 0; width: min(420px, 100%); -webkit-app-region: no-drag; }
.title-editor-field { display: flex; align-items: center; gap: 4px; padding: 3px; border: 1px solid var(--border-color-strong); border-radius: 8px; background: var(--bg-input); transition: border-color 140ms, box-shadow 140ms; }
.title-editor-field:focus-within { border-color: var(--text-tertiary); box-shadow: 0 0 0 2px var(--alpha-2020200a); }
.title-editor-field input { appearance: none; min-width: 0; width: 100%; padding: 5px 7px; border: 0; border-radius: 4px; background: transparent; outline: none; box-shadow: none; font-size: var(--font-size-ui); line-height: 1.6; color: var(--text-primary); }
.title-editor-actions { display: flex; gap: 2px; flex-shrink: 0; }
.title-editor-actions .icon-button { width: 28px; height: 28px; }
.title-editor-actions .title-save { background: var(--bg-hover); color: var(--text-primary); }
.title-editor-error { display: block; margin: 6px 4px 0; font-size: var(--font-size-caption); line-height: 1.5; color: var(--color-danger); }
.invalid .title-editor-field { border-color: var(--color-danger); }
.compact { width: 100%; padding: 3px 0; }
@media(max-width:767px) { .title-editor-actions .icon-button { min-width: 32px; min-height: 32px; } }
</style>
